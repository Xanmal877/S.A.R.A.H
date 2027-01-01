import { Quaternion, Vector3 } from 'three';

const up = new Vector3(0, 1, 0);
const world = node => node.getWorldPosition(new Vector3());
const spacing = 0.4;
const intervals = 6;

function measure(side, getBone, hips) {
  const [thigh, shin, foot, arm, elbow] = ['UpperLeg', 'LowerLeg', 'Foot', 'UpperArm', 'LowerArm']
    .map(name => getBone(side + name));
  if (!thigh?.isObject3D || thigh.parent !== hips || shin?.parent !== thigh || foot?.parent !== shin ||
      !arm?.isObject3D || elbow?.parent !== arm || !hips.getObjectById(arm.id)) return null;
  const upper = -shin.position.y;
  const lower = -foot.position.y;
  // Normalized fixture: straight down at bind, identity leg rotations, no toe joint.
  if (![upper, lower].every(n => Number.isFinite(n) && n > 0.2) ||
      [shin, foot].some(n => Math.hypot(n.position.x, n.position.z) > 1e-7) ||
      [thigh, shin, foot].some(n => n.quaternion.w !== 1)) return null;
  return { thigh, shin, foot, arm, elbow, upper, lower, ankle: world(foot),
    rest: [thigh, shin, foot, arm, elbow].map(node => [node, node.quaternion.clone()]) };
}

// Seven alternating swings. The opening and closing half steps gather both feet
// under the body. Each intervening swing passes a fixed world-space support.
function targets(t) {
  const phase = t * intervals;
  const index = Math.round(phase);
  const start = Math.max(0, index - 0.5);
  const end = Math.min(intervals, index + 0.5);
  const u = (phase - start) / (end - start);
  const from = Math.max(0, index - 1);
  const to = Math.min(intervals, index + 1);
  const travel = from + (to - from) * u * u * (3 - 2 * u);
  const swing = { lead: (travel - phase) * spacing, lift: 0.075 * Math.sin(Math.PI * u) ** 2 };
  const plant = { lead: (index - phase) * spacing, lift: 0 };
  return index % 2 ? [plant, swing] : [swing, plant];
}

function pose(leg, { lead, lift }, drop, axis, counter) {
  const { thigh, shin, foot, arm, elbow, upper, lower } = leg;
  const down = upper + lower - drop - lift;
  const reach = Math.hypot(lead, down);
  const cosine = (a, b, c) => Math.min(1, (a * a + b * b - c * c) / (2 * a * b));
  const hip = Math.atan2(lead, down) + Math.acos(cosine(upper, reach, lower));
  const knee = Math.acos(cosine(upper, lower, reach)) - Math.PI;
  thigh.quaternion.setFromAxisAngle(axis, hip);
  shin.quaternion.setFromAxisAngle(axis, knee);
  foot.quaternion.setFromAxisAngle(axis, -hip - knee);
  // Swing from relaxed, letting the trailing elbow open a little.
  arm.quaternion.premultiply(new Quaternion().setFromAxisAngle(axis, 0.32 * counter));
  if (counter < 0) elbow.quaternion.slerp(new Quaternion(), -0.25 * counter);
}

function stride(hips, legs, axis, t) {
  const feet = targets(t);
  // Lower the pelvis at weight transfer, rise over the planted foot. Reserve
  // some knee flexion even at midstance; fade it out at the two stands.
  const weight = Math.min(1, 12 * t, 12 * (1 - t));
  const drop = Math.max(...legs.map(({ upper, lower }, i) => {
    const length = upper + lower;
    const { lead, lift } = feet[i];
    return length - Math.sqrt(length * length - lead * lead) - lift;
  })) + 0.009 * weight ** 2;
  hips.position.y -= drop;
  const counter = (feet[1].lead - feet[0].lead) / spacing;
  pose(legs[0], feet[0], drop, axis, counter);
  pose(legs[1], feet[1], drop, axis, -counter);
}

// Bind after upperBodyRig has relaxed the arms. For the upright, unscaled
// diagnostic VRM0, normalized left is local +X; rotateVRM0 turns forward
// (up cross left) from local -Z to world +Z. View from -X for screen right.
export function walkRig(body, getBone) {
  if (!body?.isObject3D || typeof getBone !== 'function') return null;
  const hips = getBone('hips');
  if (!hips?.isObject3D || hips === body || !body.getObjectById(hips.id)) return null;
  const legs = ['left', 'right'].map(side => measure(side, getBone, hips));
  if (legs.includes(null)) return null;
  const axis = legs[0].thigh.position.clone().sub(legs[1].thigh.position).normalize();
  const rotation = hips.getWorldQuaternion(new Quaternion());
  const forward = up.clone().cross(axis).applyQuaternion(rotation);
  if (!(axis.lengthSq() > 0.99 && Math.abs(axis.y) < 1e-7 &&
      up.clone().applyQuaternion(rotation).distanceTo(up) < 1e-7 &&
      hips.getWorldScale(new Vector3()).distanceTo(new Vector3(1, 1, 1)) < 1e-7 &&
      legs.every(leg => Math.abs(leg.ankle.y - world(body).y - 0.03) < 1e-6))) return null;
  const stand = body.position.clone();
  const pelvis = hips.position.clone();
  const start = world(body);
  function reset() {
    body.position.copy(stand);
    hips.position.copy(pelvis);
    for (const leg of legs) for (const [node, q] of leg.rest) node.quaternion.copy(q);
  }
  function sample(t) {
    if (!Number.isFinite(t) || t < 0 || t > 1) return null;
    reset();
    const target = start.clone().addScaledVector(forward, t * intervals * spacing);
    if (t > 0) body.position.copy(body.parent ? body.parent.worldToLocal(target) : target);
    if (t > 0 && t < 1) stride(hips, legs, axis, t);
    const origin = world(body);
    const distance = origin.distanceTo(start);
    const [left, right] = legs.map(leg => world(leg.foot));
    const contact = Math.round(t * intervals);
    const support = contact % 2 ? 0 : 1;
    const pin = legs[support].ankle.clone().addScaledVector(forward, contact * spacing);
    if (![distance, ...left, ...right].every(Number.isFinite) ||
        [left, right][support].distanceTo(pin) > 1e-6 ||
        Math.abs(Math.min(left.y, right.y) - origin.y - 0.03) > 1e-6) {
      reset();
      return null;
    }
    return { distance, origin: { ...origin }, left: { ...left }, right: { ...right } };
  }
  return { sample, reset };
}
