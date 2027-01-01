// DO NOT MODIFY WITHOUT OWNER APPROVAL
// timeout 30s node upper-body-probe.mjs — synthetic geometry only, no importer or renderer.
import assert from 'node:assert/strict';
import { Bone, Group, Vector3 } from 'three';
import { seatRig } from './visual/seat-rig.js';
import { upperBodyRig } from './visual/upper-body-rig.js';

const sides = [['left', -1], ['right', 1]];
const world = node => node.getWorldPosition(new Vector3());

function fixture(transformed) {
  const parent = new Group();
  const body = new Group();
  parent.add(body);
  if (transformed) {
    parent.position.set(1.1, -0.3, 0.4);
    parent.rotation.set(0.42, 1.8, -0.23);
    parent.scale.setScalar(1.35);
    body.rotation.set(-0.3, 0.2, 0.13);
    body.scale.setScalar(0.8);
  }
  const bones = new Map();
  function add(name, base, x, y) {
    const joint = new Bone();
    joint.position.set(x, y, 0);
    base.add(joint);
    bones.set(name, joint);
    return joint;
  }
  const hips = add('hips', body, 0, 0.93);
  const spine = add('spine', hips, 0, 0.19);
  const chest = add('chest', spine, 0, 0.19);
  chest.rotation.y = 0.52;
  for (const [side, sign] of sides) {
    const thigh = add(side + 'UpperLeg', hips, sign * 0.12, 0);
    const knee = add(side + 'LowerLeg', thigh, 0, -0.43);
    add(side + 'Foot', knee, 0, -0.41);
    const shoulder = add(side + 'Shoulder', chest, sign * 0.1, 0.09);
    shoulder.rotation.x = sign * 0.31;
    const upper = add(side + 'UpperArm', shoulder, sign * 0.105, 0);
    upper.rotation.z = 0.08;
    const lower = add(side + 'LowerArm', upper, sign * 0.28 + 0.01, 0);
    lower.rotation.y = -0.04;
    add(side + 'Hand', lower, sign * 0.24 - 0.01, 0);
  }
  return { body, parent, bones, bone: name => bones.get(name) };
}

function snapshot({ body, bones }, excludeArms = false) {
  const nodes = [body];
  for (const [name, node] of bones) if (!excludeArms || !name.endsWith('Arm')) nodes.push(node);
  return nodes.map(node => [...node.position, ...node.quaternion, ...node.scale]);
}

function measure(bone, pose) {
  const chest = bone('chest');
  const hands = sides.map(([side, sign]) => {
    const [upper, elbow, wrist] = ['UpperArm', 'LowerArm', 'Hand'].map(name =>
      chest.worldToLocal(world(bone(side + name))));
    const arm = elbow.clone().sub(upper);
    const fore = wrist.clone().sub(elbow);
    const bend = arm.angleTo(fore) * 180 / Math.PI;
    assert.ok(Math.abs(arm.length() - bone(side + 'LowerArm').position.length()) < 1e-8);
    assert.ok(Math.abs(fore.length() - bone(side + 'Hand').position.length()) < 1e-8);
    assert.ok(bend > 8 && bend < 140, `${side} ${pose}: ${bend}`);
    if (pose === 'relaxed') {
      assert.ok(arm.y < -0.24 && wrist.y < upper.y - 0.31 && wrist.z > 0.16 && wrist.x * sign > 0);
    } else if (pose === 'folded') {
      assert.ok(elbow.x * sign > 0 && wrist.x * sign < 0 && wrist.z > 0.12 && fore.y > 0 && bend > 90);
    } else if (pose === 'stretch') {
      assert.ok(arm.y > 0.23 && wrist.y > upper.y + 0.45 && bend < 35);
    }
    return wrist;
  });
  if (pose === 'folded') assert.ok(Math.abs(hands[0].y - hands[1].y) > 0.04);
  return hands;
}

function exercise(transformed) {
  const model = fixture(transformed);
  const { body, bone, parent } = model;
  const rest = snapshot(model);
  const seat = seatRig(body, bone);
  const rig = upperBodyRig(body, bone);
  assert.ok(rig && seat);
  const relaxed = measure(bone, 'relaxed');
  const ledge = { id: 'bench', x: -0.6, y: 0.7, z: 0.1, width: 1.2 };
  assert.equal(seat.sit(ledge, 0.6).status, 'completed');
  const seated = snapshot(model, true);
  assert.ok(rig.command('folded'));
  assert.ok(rig.sample(0.42));
  const mid = snapshot(model);
  for (const value of [NaN, -0.1, Infinity, 1.1, '1', null]) assert.equal(rig.sample(value), false);
  for (const invalid of ['reset', 'constructor', null, {}]) assert.equal(rig.command(invalid), false);
  assert.deepEqual(snapshot(model), mid);
  assert.ok(rig.sample(1));
  const folded = measure(bone, 'folded');
  assert.ok(rig.sample(0.42));
  assert.deepEqual(snapshot(model), mid);
  assert.ok(rig.command('stretch') && rig.sample(0));
  assert.deepEqual(snapshot(model), mid);
  let last = measure(bone, 'transition');
  for (let i = 1; i <= 32; i++) {
    assert.ok(rig.sample(i / 32));
    const next = measure(bone, 'transition');
    next.forEach((point, j) => assert.ok(point.distanceTo(last[j]) < 0.09));
    last = next;
  }
  const stretch = measure(bone, 'stretch');
  assert.deepEqual(snapshot(model, true), seated);
  assert.equal(seat.follow({ ...ledge, x: -0.31 }).status, 'completed');
  assert.equal(seat.release().status, 'completed');
  parent.rotation.z += 0.45;
  measure(bone, 'stretch').forEach((point, i) => assert.ok(point.distanceTo(stretch[i]) < 1e-8));
  assert.ok(rig.command('relaxed') && rig.sample(1));
  measure(bone, 'relaxed').forEach((point, i) => assert.ok(point.distanceTo(relaxed[i]) < 1e-8));
  rig.reset();
  assert.equal(rig.sample(1), false);
  assert.deepEqual(snapshot(model), rest);
  return { relaxed, folded, stretch };
}

const faults = [
  m => m.bones.delete('rightHand'),
  m => m.bones.set('rightLowerArm', m.bone('leftLowerArm')),
  m => m.bone('rightHand').position.setScalar(0),
  m => m.bone('rightHand').position.setX(NaN),
  m => m.bone('rightUpperArm').quaternion.set(0, 0, 0, 0),
  m => m.bone('rightShoulder').removeFromParent(),
  m => m.bone('spine').scale.setScalar(0),
];
for (const corrupt of faults) {
  const model = fixture(false);
  corrupt(model);
  const before = snapshot(model);
  assert.equal(upperBodyRig(model.body, model.bone), null);
  assert.deepEqual(snapshot(model), before);
}
const plain = exercise(false);
const transformed = exercise(true);
for (const [pose, hands] of Object.entries(plain)) {
  hands.forEach((point, i) => assert.ok(point.distanceTo(transformed[pose][i]) < 1e-8));
}
console.log('VRM UPPER BODY PROBE OK', JSON.stringify({ refused: faults.length, chestLocalWrists: plain }));
