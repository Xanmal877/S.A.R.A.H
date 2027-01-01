import { Quaternion, Vector3 } from 'three';
import { ledgeContact } from '../logic/ledge.js';

const down = new Vector3(0, -1, 0);
const forward = new Vector3(0, 0, 1);
const position = bone => bone.getWorldPosition(new Vector3());

function belongsTo(bone, body) {
  for (let node = bone?.parent; node; node = node.parent) if (node === body) return true;
  return false;
}

function aim(joint, tip, direction) {
  const localDirection = direction.clone().applyQuaternion(joint.parent.getWorldQuaternion(new Quaternion()).invert());
  const current = joint.parent.worldToLocal(position(tip)).sub(joint.position).normalize();
  joint.quaternion.premultiply(new Quaternion().setFromUnitVectors(current, localDirection));
}

export function seatRig(body, getBone) {
  const legs = ['left', 'right'].map(side => ['UpperLeg', 'LowerLeg', 'Foot'].map(name => getBone(`${side}${name}`)));
  if (legs.some(leg => leg.some(bone => !belongsTo(bone, body)))) return null;
  const lengths = legs.flatMap(([hip, knee, foot]) => [position(hip).distanceTo(position(knee)), position(knee).distanceTo(position(foot))]);
  if (lengths.some(length => !Number.isFinite(length) || length < 0.001)) return null;
  const stand = body.position.clone();
  const rest = legs.map(leg => leg.map(bone => bone.quaternion.clone()));
  // Adapted from Uvi SeatPose: midpoint of hips minus a thigh-length allowance.
  const allowance = 0.095 * (lengths[0] + lengths[2]);
  const halfWidth = position(legs[0][0]).distanceTo(position(legs[1][0])) / 2 + allowance;
  const sample = () => position(legs[0][0]).lerp(position(legs[1][0]), 0.5).addScaledVector(down, allowance);
  let pin;

  function place(op, ledgeId, target) {
    const anchor = new Vector3(target.x, target.y, target.z);
    // body.position is in parent space, unlike the world-space contact probe.
    const measured = sample();
    const toLocal = v => body.parent ? body.parent.worldToLocal(v) : v;
    body.position.add(toLocal(anchor.clone()).sub(toLocal(measured)));
    const contact = sample();
    const error = contact.distanceTo(anchor);
    const reached = error <= 0.0001;
    if (!reached) reset();
    return { op, status: reached ? 'completed' : 'unsupported', ledgeId, target,
      contact: { x: contact.x, y: contact.y, z: contact.z }, error };
  }

  function reset() {
    legs.forEach((leg, side) => leg.forEach((bone, i) => bone.quaternion.copy(rest[side][i])));
    body.position.copy(stand);
    pin = undefined;
  }

  return {
    sit(ledge, offset) {
      const target = ledgeContact(ledge, offset, halfWidth);
      if (!ledge?.id || !target) return { op: 'sit', status: 'unsupported', reason: 'Ledge does not fit measured hips' };
      if (!pin) for (const [hip, knee, foot] of legs) {
        aim(hip, knee, forward);
        aim(knee, foot, down);
      }
      pin = { ledgeId: ledge.id, offset };
      return place('sit', pin.ledgeId, target);
    },
    follow(ledge, offset = pin?.offset) {
      if (!pin || (ledge && ledge.id !== pin.ledgeId)) return { op: 'follow', status: 'ignored' };
      const target = ledgeContact(ledge, offset, halfWidth);
      if (target) return place('follow', pin.ledgeId, target);
      const { ledgeId } = pin;
      reset();
      return { op: 'follow', status: 'lost-support', ledgeId };
    },
    release() {
      if (!pin) return { op: 'release', status: 'ignored' };
      const { ledgeId } = pin;
      reset();
      return { op: 'release', status: 'completed', ledgeId };
    },
  };
}