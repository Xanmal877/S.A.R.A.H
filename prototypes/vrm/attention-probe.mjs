// DO NOT MODIFY WITHOUT OWNER APPROVAL
// timeout 15s node attention-probe.mjs — synthetic FK only, no importer or renderer.
import assert from 'node:assert/strict';
import { Bone, Group, Vector3 } from 'three';
import { diagnosticVrm0 } from './data/diagnostic-vrm0.mjs';
import { attentionRig } from './visual/attention-rig.js';
import { seatRig } from './visual/seat-rig.js';
import { upperBodyRig } from './visual/upper-body-rig.js';
import { walkRig } from './visual/walk-rig.js';

// Recreate the fixture joints under the same half-turn as rotateVRM0.
const bytes = diagnosticVrm0();
const { nodes } = JSON.parse(bytes.toString('utf8', 20, 20 + bytes.readUInt32LE(12)));
const body = new Group();
const scene = new Group();
body.add(scene);
scene.rotation.y = Math.PI;
function attach(index, parent) {
  const { name, translation, children } = nodes[index];
  const joint = new Bone();
  joint.name = name;
  joint.position.fromArray(translation);
  parent.add(joint);
  for (const child of children ?? []) attach(child, joint);
}
attach(nodes.findIndex(node => node.name === 'hips'), scene);
const bone = name => scene.getObjectByName(name);
const joints = nodes.filter(node => node.name).map(node => bone(node.name));
const sides = ['left', 'right'];
const eps = 1e-7;
const world = node => node.getWorldPosition(new Vector3());
const snapshot = (all = true) => [body, scene, ...joints]
  .filter(node => all || !['neck', 'head'].includes(node.name))
  .map(node => [...node.position, ...node.quaternion, ...node.scale]);
const point = ({ x, y, z }) => new Vector3(x, y, z);
const close = (actual, expected, label) => assert.ok(actual.distanceTo(expected) < eps,
  `${label}: ${actual.toArray()} != ${expected.toArray()}`);

const seat = seatRig(body, bone);
assert.ok(upperBodyRig(body, bone));
const walk = walkRig(body, bone);
const rest = snapshot();
const standing = snapshot(false);
const start = joints.map(world);
assert.equal(attentionRig(null, bone), null);
assert.equal(attentionRig(body, null), null);
assert.equal(attentionRig(new Group(), bone), null);
for (const missing of ['neck', 'head', 'leftFoot', 'rightLowerLeg', 'hips']) {
  assert.equal(attentionRig(body, name => name === missing ? null : bone(name)), null);
}
assert.equal(attentionRig(body, name => name === 'leftFoot' ? bone('rightFoot') : bone(name)), null);
body.scale.setScalar(1.1);
assert.equal(attentionRig(body, bone), null);
body.scale.setScalar(1);
const rig = attentionRig(body, bone);
assert.ok(rig);
assert.deepEqual(snapshot(), rest);
assert.equal(rig.sample(1), null);

// Use a point one unit in front of the head. A command echo cannot substitute
// for the measured FK vector, particularly during a turn or after reset.
function checkGaze(receipt, yaw, pitch) {
  const head = bone('head');
  const actual = head.localToWorld(new Vector3(0, 0, -1)).sub(world(head));
  close(point(receipt.gaze), actual, 'gaze receipt');
  if (yaw !== undefined) {
    const y = yaw * Math.PI / 180;
    const p = pitch * Math.PI / 180;
    close(actual, new Vector3(Math.sin(y) * Math.cos(p), Math.sin(p), Math.cos(y) * Math.cos(p)), 'aim');
  }
  return actual;
}

function rejectInvalid(t) {
  const pose = snapshot();
  for (const bad of [NaN, Infinity, -Infinity, -0.001, 1.001, undefined, '0.5', {}, null, true]) {
    assert.equal(rig.sample(bad), null);
    assert.deepEqual(snapshot(), pose);
  }
  for (const args of [['cursor'], ['turn', 1], ['look', 61, 0], ['look', -61, 0], ['look', 0, 31],
    ['look', 0, -31], ['look', NaN, 0], ['look', 0, Infinity], ['look', '1', 2], ['look', 1]]) {
    assert.equal(rig.command(...args), false);
    assert.deepEqual(snapshot(), pose);
  }
  assert.ok(rig.sample(t));
  assert.deepEqual(snapshot(), pose);
}

for (const [yaw, pitch] of [[60, 30], [-60, -30], [0, 24], [35, -16]]) {
  assert.equal(rig.command('look', yaw, pitch), true);
  checkGaze(rig.sample(0), 0, 0);
  assert.deepEqual(snapshot(), rest);
  checkGaze(rig.sample(0.5), yaw / 2, pitch / 2);
  const half = snapshot();
  assert.equal(rig.command('turn'), false);
  rejectInvalid(0.5);
  checkGaze(rig.sample(1), yaw, pitch);
  for (const name of ['neck', 'head']) assert.ok(bone(name).quaternion.w < 0.9999, name);
  assert.deepEqual(snapshot(false), standing);
  rig.sample(0.5);
  assert.deepEqual(snapshot(), half);
  assert.ok(rig.command('look', -yaw, -pitch));
  checkGaze(rig.sample(0), yaw / 2, pitch / 2);
  checkGaze(rig.sample(1), -yaw, -pitch);
  checkGaze(rig.reset(), 0, 0);
  assert.deepEqual(snapshot(), rest);
}

const ledge = { id: 'seat', x: -1, y: 0.54, z: 0.7, width: 1 };
assert.equal(seat.sit(ledge, 0.5).status, 'completed');
assert.equal(attentionRig(body, bone), null);
const seated = snapshot();
assert.equal(rig.command('turn'), false);
assert.deepEqual(snapshot(), seated);
assert.ok(rig.command('look', -43, 19));
for (const x of [-1, 0.25]) {
  if (x !== ledge.x) assert.equal(seat.follow({ ...ledge, x }).status, 'completed');
  const pinned = snapshot(false);
  checkGaze(rig.sample(1), -43, 19);
  const contact = world(bone('leftUpperLeg')).lerp(world(bone('rightUpperLeg')), 0.5);
  contact.y -= 0.19 * 0.41;
  close(contact, new Vector3(x + 0.5, ledge.y, ledge.z), 'ledge contact');
  assert.deepEqual(snapshot(false), pinned);
  checkGaze(rig.reset(), 0, 0);
  assert.deepEqual(snapshot(false), pinned);
  if (x === ledge.x) assert.ok(rig.command('look', -43, 19));
}
assert.equal(seat.release().status, 'completed');
assert.ok(walk.sample(0.42));
const walking = snapshot();
assert.equal(rig.command('turn'), false);
assert.equal(rig.command('look', 20, 10), false);
assert.deepEqual(snapshot(), walking);
walk.reset();
assert.deepEqual(snapshot(), rest);

const pins = new Map();
const swings = [];
const peaks = [0, 0];
let drift = 0;
let loaded = 0;
// Infer support from FK, never from the sampler's step or intended foot.
// Both ankle and a virtual toe must stay put throughout each ground contact.
function checkFeet(receipt, step) {
  const pelvis = world(bone('hips'));
  let persistent = false;
  for (const [i, side] of sides.entries()) {
    const joint = bone(side + 'Foot');
    const ankle = world(joint);
    const toe = joint.localToWorld(new Vector3(0, -0.03, -0.12));
    close(point(receipt[side]), ankle, side);
    const lift = ankle.y - 0.03;
    assert.ok(lift >= -eps && Math.abs(toe.y - lift) < eps, `ground ${step}`);
    assert.ok(Math.abs(Math.hypot(ankle.x, ankle.z) - 0.13) < eps, `foot arc ${step}`);
    peaks[i] = Math.max(peaks[i], lift);
    if (lift > eps) {
      if (swings.at(-1) !== side) swings.push(side);
      pins.delete(side);
      continue;
    }
    if (pins.has(side)) {
      const pin = pins.get(side);
      drift = Math.max(drift, ankle.distanceTo(pin.ankle), toe.distanceTo(pin.toe));
      assert.ok(drift < eps, `slide ${side} ${step}: ${drift}`);
      persistent = true;
    } else pins.set(side, { ankle, toe });
  }
  assert.ok(pins.size && (step === 0 || persistent), `lost support ${step}`);
  if (pins.size === 1) {
    const [{ ankle }] = pins.values();
    assert.ok(Math.hypot(pelvis.x - ankle.x, pelvis.z - ankle.z) < 0.055, `unloaded plant ${step}`);
    assert.ok(pelvis.y < 0.899, `no flex ${step}`);
    loaded++;
  }
}

assert.ok(rig.command('turn'));
const poses = [];
const receipts = [];
let lastHeading = 0;
for (let step = 0; step <= 220; step++) {
  const receipt = rig.sample(step / 220);
  assert.ok(receipt, `turn ${step}`);
  checkFeet(receipt, step);
  const gaze = checkGaze(receipt);
  const forward = bone('hips').localToWorld(new Vector3(0, 0, -1)).sub(world(bone('hips')));
  const heading = Math.acos(Math.max(-1, Math.min(1, forward.z)));
  assert.ok(forward.x >= -eps && heading >= lastHeading - eps && heading - lastHeading < 0.03);
  lastHeading = heading;
  if (step === 110) assert.ok(forward.x > 0.999 && gaze.z < -0.2, 'head leads pelvis');
  poses.push(snapshot());
  receipts.push(receipt);
}
assert.deepEqual(poses[0], rest);
assert.deepEqual(swings, ['right', 'left', 'right', 'left', 'right']);
assert.ok(loaded > 0 && peaks.every(value => value > 0.04 && value < 0.08));
checkGaze(receipts.at(-1), 180, 0);
for (const [i, node] of joints.entries()) {
  const { x, y, z } = start[i];
  close(world(node), new Vector3(-x, y, -z), `opposite ${node.name}`);
}
assert.equal(rig.command('look', 20, 10), false);
for (const step of [...poses.keys()].reverse().concat([42, 203, 17, 17, 71])) {
  assert.deepEqual(rig.sample(step / 220), receipts[step], `receipt ${step}`);
  assert.deepEqual(snapshot(), poses[step], `seek ${step}`);
}
rejectInvalid(71 / 220);
checkGaze(rig.reset(), 0, 0);
assert.deepEqual(snapshot(), rest);
assert.equal(rig.sample(0), null);
assert.ok(rig.command('turn'));
assert.deepEqual(rig.sample(1), receipts.at(-1));
rig.reset();
assert.deepEqual(snapshot(), rest);
console.log('attention', JSON.stringify({ samples: poses.length, swings, drift, peaks, loaded,
  endpointJoints: joints.length, gaze: receipts.at(-1).gaze, seated: true, seek: true, reset: true }));
