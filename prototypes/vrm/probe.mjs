import assert from 'node:assert/strict';
import { Bone, Group, Vector3 } from 'three';
import { ledgeContact } from './logic/ledge.js';
import { inspectVrm } from './visual/local-vrm.js';
import { seatRig } from './visual/seat-rig.js';

function skeleton() {
  const parent = new Group();
  parent.position.set(0.18, 0, -0.2);
  parent.rotation.y = 0.35;
  const body = new Group();
  body.scale.setScalar(0.8);
  parent.add(body);
  const map = new Map();
  for (const [side, sign] of [['left', -1], ['right', 1]]) {
    let parent = body;
    for (const [name, x, y] of [['UpperLeg', sign * 0.14, 0.9], ['LowerLeg', 0, -0.38], ['Foot', 0, -0.48]]) {
      const bone = new Bone();
      bone.position.set(x, y, 0);
      parent.add(bone);
      map.set(side + name, bone);
      parent = bone;
    }
  }
  return { body, bone: name => map.get(name) };
}

function assertContact(receipt, bone, ledgeId, expected) {
  assert.equal(receipt.status, 'completed');
  assert.equal(receipt.ledgeId, ledgeId);
  const measured = bone('leftUpperLeg').getWorldPosition(new Vector3())
    .lerp(bone('rightUpperLeg').getWorldPosition(new Vector3()), 0.5);
  measured.y -= 0.095 * 2 * 0.38 * 0.8;
  assert.ok(measured.distanceTo(expected) < 1e-7);
  assert.ok(measured.distanceTo(new Vector3(receipt.contact.x, receipt.contact.y, receipt.contact.z)) < 1e-7);
  assert.ok(receipt.error < 1e-7);
}

function glb(json) {
  const encoded = new TextEncoder().encode(JSON.stringify(json));
  const size = Math.ceil(encoded.length / 4) * 4;
  const bytes = new ArrayBuffer(20 + size);
  const header = new DataView(bytes);
  [0x46546c67, 2, bytes.byteLength, size, 0x4e4f534a].forEach((n, i) => header.setUint32(4 * i, n, true));
  new Uint8Array(bytes, 20).fill(0x20);
  new Uint8Array(bytes, 20).set(encoded);
  return bytes;
}

const { body, bone } = skeleton();
assert.equal(seatRig(body, name => name === 'leftFoot' ? null : bone(name)), null);
const seat = seatRig(body, bone);
assert.ok(seat);
const ledge = { id: 'synthetic', x: -0.5, y: 0.72, z: 0.1, width: 1 };
const stand = body.position.clone();
const hip = bone('leftUpperLeg');
const knee = bone('leftLowerLeg');
const foot = bone('leftFoot');
const rest = hip.quaternion.clone();
assert.equal(seat.sit({ ...ledge, width: 0.01 }, 0.5).status, 'unsupported');
assert.ok(body.position.equals(stand));
const seated = seat.sit(ledge, 0.5);
assertContact(seated, bone, ledge.id, new Vector3(0, 0.72, 0.1));
const world = joint => joint.getWorldPosition(new Vector3());
assert.ok(world(knee).sub(world(hip)).normalize().distanceTo(new Vector3(0, 0, 1)) < 1e-7);
assert.ok(world(foot).sub(world(knee)).normalize().distanceTo(new Vector3(0, -1, 0)) < 1e-7);
assert.equal(seat.follow({ ...ledge, id: 'different', x: 2 }).status, 'ignored');
assertContact(seat.follow({ ...ledge, x: 0.25, y: 0.82 }), bone, ledge.id, new Vector3(0.75, 0.82, 0.1));
assert.equal(seat.release().status, 'completed');
assert.ok(body.position.equals(stand) && hip.quaternion.equals(rest));
assert.equal(seat.follow(ledge).status, 'ignored');
assert.equal(seat.sit(ledge, 0.5).status, 'completed');
assert.equal(seat.follow(null).status, 'lost-support');
assert.ok(body.position.equals(stand) && hip.quaternion.equals(rest));
assert.equal(ledgeContact(ledge, -1, 0.25).x, -0.25);
assert.equal(ledgeContact(ledge, 2, 0.25).x, 0.25);

const json = { extensions: { VRMC_vrm: {} } };
assert.doesNotThrow(() => inspectVrm(glb(json)));
assert.throws(() => inspectVrm(glb({ ...json, images: [{ uri: 'texture.png' }] })), /non-embedded/);
assert.throws(() => inspectVrm(glb({ ...json, buffers: [{ uri: 'https://example.invalid/a.bin' }] })), /non-embedded/);
assert.throws(() => inspectVrm(glb({})), /No VRM extension/);
console.log(JSON.stringify({ seated }));
console.log('VRM PROBE OK: synthetic leg pose, measured contact, follow, release, refusal and GLB preflight');