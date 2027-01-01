import { Quaternion, Vector3 } from 'three';

const left = new Vector3(1, 0, 0);
const up = new Vector3(0, 1, 0);
const unit = new Vector3(1, 1, 1);
const identity = new Quaternion();
const world = node => node.getWorldPosition(new Vector3());
const epsilon = 1e-7;
const seatOffset = 0.42;

function ease(t, from, to) {
  const u = Math.min(1, Math.max(0, (t - from) / (to - from)));
  return u * u * (3 - 2 * u);
}

function bind(body, getBone) {
  if (!body?.isObject3D || typeof getBone !== 'function') return null;
  const joints = {};
  function joint(name, parent, x, y, relaxed = false) {
    const node = getBone(name);
    if (!node?.isObject3D || !node.matrixAutoUpdate || node.parent !== parent ||
        !node.scale.equals(unit) || !(node.position.distanceTo(new Vector3(x, y, 0)) < epsilon) ||
        !(Math.abs(node.quaternion.lengthSq() - 1) < epsilon) ||
        (!relaxed && !node.quaternion.equals(identity))) return false;
    joints[name] = node;
    return true;
  }
  const root = getBone('hips')?.parent;
  if (!root || !body.getObjectById(root.id) || !joint('hips', root, 0, 0.9) ||
      !joint('spine', joints.hips, 0, 0.2) || !joint('chest', joints.spine, 0, 0.15) ||
      !joint('neck', joints.chest, 0, 0.2) || !joint('head', joints.neck, 0, 0.14)) return null;
  const origin = world(body);
  const rotation = root.getWorldQuaternion(new Quaternion());
  if (!(world(root).distanceTo(origin) < epsilon && root.getWorldScale(new Vector3()).distanceTo(unit) < epsilon &&
      up.clone().applyQuaternion(rotation).distanceTo(up) < epsilon)) return null;
  for (const [side, sign] of [['left', 1], ['right', -1]]) {
    if (!joint(side + 'UpperLeg', joints.hips, sign * 0.13, 0) ||
        !joint(side + 'LowerLeg', joints[side + 'UpperLeg'], 0, -0.41) ||
        !joint(side + 'Foot', joints[side + 'LowerLeg'], 0, -0.46) ||
        !joint(side + 'UpperArm', joints.chest, sign * 0.17, 0.13, true) ||
        !joint(side + 'LowerArm', joints[side + 'UpperArm'], sign * 0.27, 0, true) ||
        !joint(side + 'Hand', joints[side + 'LowerArm'], sign * 0.27, 0)) return null;
    if (!(world(joints[side + 'UpperArm']).y - world(joints[side + 'LowerArm']).y > 0.25)) return null;
  }
  return { joints, origin, rotation, root };
}

// Work in the normalized hips parent's frame: forward is -Z. Roll the pelvis
// under the spine before the shoulders follow; keep the chin tucked until late.
function pose(joints, t) {
  const sit = ease(t, 0, 0.5);
  const roll = ease(t, 0.47, 0.92);
  const gather = ease(t, 0, 0.21) * (1 - ease(t, 0.21, 0.43));
  const pitch = 0.65 * ease(t, 0.23, 0.5) + (Math.PI / 2 - 0.65) * roll;
  const rear = seatOffset * ease(t, 0.1, 0.5);
  const { hips, spine, neck } = joints;
  const length = -joints.leftLowerLeg.position.y - joints.leftFoot.position.y;
  hips.position.y -= length * sit;
  hips.position.z += rear;
  hips.quaternion.setFromAxisAngle(left, pitch);
  spine.quaternion.setFromAxisAngle(left, -0.48 * gather - 0.34 * sit * (1 - roll));
  neck.quaternion.setFromAxisAngle(left, 0.26 * gather - 0.22 * sit * (1 - ease(t, 0.75, 1)));
  for (const side of ['left', 'right']) {
    placeLeg(joints, side, t, pitch, rear, length * (1 - sit));
    const arm = joints[side + 'UpperArm'];
    const elbow = joints[side + 'LowerArm'];
    const direction = elbow.position.clone().applyQuaternion(arm.quaternion);
    const lift = Math.atan2(-direction.z, -direction.y);
    const reach = 1.05 * ease(t, 0, 0.26) * (1 - ease(t, 0.26, 0.62));
    arm.quaternion.premultiply(new Quaternion().setFromAxisAngle(left, reach - lift * ease(t, 0.8, 1)));
    elbow.quaternion.slerp(identity, ease(t, 0.48, 0.88));
  }
}

function placeLeg(joints, side, t, pitch, rear, down) {
  const thigh = joints[side + 'UpperLeg'];
  const shin = joints[side + 'LowerLeg'];
  const foot = joints[side + 'Foot'];
  const a = -shin.position.y;
  const b = -foot.position.y;
  // Neither heel leaves its pin until seated. Unfold the knee only while
  // unloaded, with a low arc that clears the floor until full extension.
  const swing = ease(t, 0.55, 0.96);
  const lift = 0.065 * Math.sin(Math.PI * swing);
  const cosine = (rear ** 2 + down ** 2 - a * a - b * b) / (2 * a * b);
  const bend = Math.acos(Math.min(1, Math.max(-1, cosine))) * (1 - swing);
  const lead = swing ? Math.sqrt(a * a + b * b + 2 * a * b * Math.cos(bend) - lift ** 2) : rear;
  const flex = Math.atan2(lead, down - lift) + Math.atan2(b * Math.sin(bend), a + b * Math.cos(bend));
  thigh.quaternion.setFromAxisAngle(left, flex - pitch);
  shin.quaternion.setFromAxisAngle(left, -bend);
  foot.quaternion.setFromAxisAngle(left, bend - flex + swing * Math.PI / 2);
}

// Contact is the diagnostic joint envelope, not a skinned sole or skull.
function measure({ joints, origin }, pins, t) {
  const points = Object.fromEntries(Object.entries(joints).map(([name, node]) => [name, world(node)]));
  const floor = origin.y + 0.03;
  if (Object.values(points).some(p => !p.toArray().every(Number.isFinite) || p.y < floor - epsilon)) return null;
  const { head, hips, chest, leftFoot: left, rightFoot: right } = points;
  const support = Object.entries({ left, right, hips, chest, head })
    .filter(([, p]) => Math.abs(p.y - floor) <= epsilon).map(([name]) => name);
  if (t <= 0.55 && (left.distanceTo(pins[0]) > epsilon || right.distanceTo(pins[1]) > epsilon)) return null;
  if (t >= 0.5 && !support.includes('hips')) return null;
  return { origin: { ...origin }, head: { ...head }, hips: { ...hips }, left: { ...left }, right: { ...right }, support };
}

// Bind after upperBodyRig has relaxed the diagnostic. Reset before handing
// the same joints to any other motion; sample in descending order to rise.
export function reclineRig(body, getBone) {
  const rig = bind(body, getBone);
  if (!rig) return null;
  const { joints, root, rotation, origin } = rig;
  const pins = [world(joints.leftFoot), world(joints.rightFoot)];
  const center = joints.hips.position.clone();
  const rest = Object.values(joints).map(node => [node, node.quaternion.clone()]);
  function reset() {
    joints.hips.position.copy(center);
    for (const [node, q] of rest) node.quaternion.copy(q);
  }
  function sample(t) {
    if (!Number.isFinite(t) || t < 0 || t > 1 || !(world(root).distanceTo(origin) < epsilon &&
        root.getWorldQuaternion(new Quaternion()).angleTo(rotation) < epsilon &&
        root.getWorldScale(new Vector3()).distanceTo(unit) < epsilon)) return null;
    reset();
    if (t > 0) pose(joints, t);
    const receipt = measure(rig, pins, t);
    if (!receipt) reset();
    return receipt;
  }
  return { sample, reset };
}
