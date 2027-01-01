import { Matrix4, Quaternion, Vector3 } from 'three';

const radians = Math.PI / 180;
const commands = ['relaxed', 'folded', 'stretch'];

// Work below the spine so even a scaled or rotated scene parent drops out.
function chain(node, ancestor) {
  const path = [];
  while (node !== ancestor) {
    if (!node?.isObject3D || path.includes(node) || !node.matrixAutoUpdate ||
        !node.position.toArray().every(Number.isFinite) ||
        !(Math.abs(node.quaternion.lengthSq() - 1) < 1e-6) ||
        !node.scale.toArray().every(n => Number.isFinite(n) && n > 0 && n === node.scale.x)) return null;
    path.push(node);
    node = node.parent;
  }
  return path;
}

function frame(axis, bend) {
  const normal = axis.clone().cross(bend).normalize();
  return new Quaternion().setFromRotationMatrix(new Matrix4().makeBasis(axis, normal.clone().cross(axis), normal));
}

function measure([upper, lower, hand], spine) {
  const path = chain(upper, spine);
  if (!path?.length || lower?.parent !== upper || hand?.parent !== lower || !chain(hand, upper)) return null;
  const origin = new Vector3();
  const parent = new Quaternion();
  let scale = 1;
  for (const node of path.reverse()) {
    origin.addScaledVector(node.position.clone().applyQuaternion(parent), scale);
    scale *= node.scale.x;
    if (node !== upper) parent.multiply(node.quaternion);
  }
  const length = lower.position.length() * scale;
  const reach = hand.position.length() * scale * lower.scale.x;
  if (![length, reach].every(n => Number.isFinite(n) && n > 1e-6)) return null;
  const rest = [upper.quaternion.clone(), lower.quaternion.clone()];
  const foreAxis = hand.position.clone().normalize().applyQuaternion(rest[1]);
  return { upper, lower, origin, parent, length, reach, path, rest, foreAxis };
}

function calibrate(arms) {
  const [a, b] = arms.map(arm => arm.origin);
  const left = a.clone().sub(b);
  const width = left.length();
  const up = a.clone().lerp(b, 0.5).projectOnPlane(left.normalize());
  if (!(width > 1e-6 && up.length() > 1e-6)) return false;
  const front = up.normalize().clone().cross(left).normalize();
  for (const [i, arm] of arms.entries()) {
    const { upper, lower, parent, reach, length, path } = arm;
    if (path.includes(arms[1 - i].upper)) return false;
    const sign = i ? -1 : 1;
    const out = left.clone().multiplyScalar(sign);
    const rest = parent.clone().multiply(upper.quaternion);
    const axis = lower.position.clone().normalize();
    const hinge = front.clone().applyQuaternion(rest.clone().invert());
    if (!(axis.clone().applyQuaternion(rest).dot(out) > 0.6)) return false;
    const tuck = Math.max(0, width / 2 - 0.78 * reach) / length;
    if (!(tuck < 0.42 && reach / length > 0.5 && reach / length < 1.6)) return false;
    // Elevation, outward splay, inward elbow-plane roll and flexion. Stagger the crossed forearms.
    arm.poses = {
      relaxed: [12, 8, 26, 54],
      folded: [45 + sign * 6, -Math.asin(tuck) / radians, 72 - sign * 5, 108 + sign * 3],
      stretch: [164, 12, 62, 17],
    };
    arm.axes = { out, up, front, axis, bend: hinge.projectOnPlane(axis).normalize() };
    arm.inverseFrame = frame(axis, arm.axes.bend).invert();
    arm.inverseParent = parent.clone().invert();
    if (!(arm.foreAxis.dot(axis) > 0.6)) return false;
  }
  return true;
}

function solve(arm, angles) {
  const [lift, spread, roll, flex] = angles.map(value => value * radians);
  const { out, up, front, axis, bend } = arm.axes;
  const swing = front.clone().multiplyScalar(Math.sin(lift)).addScaledVector(up, -Math.cos(lift));
  const tangent = front.clone().multiplyScalar(Math.cos(lift)).addScaledVector(up, Math.sin(lift));
  const direction = swing.clone().multiplyScalar(Math.cos(spread)).addScaledVector(out, Math.sin(spread));
  const inward = swing.multiplyScalar(Math.sin(spread)).addScaledVector(out, -Math.cos(spread));
  const plane = tangent.multiplyScalar(Math.cos(roll)).addScaledVector(inward, Math.sin(roll));
  const upper = arm.inverseParent.clone().multiply(frame(direction, plane)).multiply(arm.inverseFrame);
  const target = axis.clone().multiplyScalar(Math.cos(flex)).addScaledVector(bend, Math.sin(flex));
  const lower = new Quaternion().setFromUnitVectors(arm.foreAxis, target).multiply(arm.rest[1]);
  return [upper, lower];
}

// Bind once at rest. command() captures the current pose; sample() seeks within that transition.
export function upperBodyRig(body, getBone) {
  if (!body?.isObject3D || typeof getBone !== 'function' ||
      !body.position.toArray().every(Number.isFinite) || !(Math.abs(body.quaternion.lengthSq() - 1) < 1e-6) ||
      !body.scale.toArray().every(n => Number.isFinite(n) && n > 0)) return null;
  const spine = getBone('spine');
  if (!chain(spine, body)?.length) return null;
  const arms = ['left', 'right'].map(side =>
    measure(['UpperArm', 'LowerArm', 'Hand'].map(name => getBone(side + name)), spine));
  if (arms.includes(null) || !calibrate(arms)) return null;
  let target;
  let restWeight = 0;
  let startRest;
  function command(name) {
    if (!commands.includes(name)) return false;
    target = name;
    startRest = restWeight;
    for (const arm of arms) arm.start = arm.current ?? arm.poses.relaxed;
    return true;
  }
  function sample(t) {
    if (!target || !Number.isFinite(t) || t < 0 || t > 1) return false;
    const weight = t * t * (3 - 2 * t);
    const angles = arms.map(arm => arm.poses[target].map((end, i) => arm.start[i] * (1 - weight) + end * weight));
    const blend = startRest * (1 - weight);
    const poses = arms.map((arm, i) => solve(arm, angles[i]).map((q, j) => q.slerp(arm.rest[j], blend)));
    if (poses.flat().some(q => !(Math.abs(q.lengthSq() - 1) < 1e-5))) return false;
    restWeight = blend;
    arms.forEach((arm, i) => {
      arm.current = angles[i];
      arm.upper.quaternion.copy(poses[i][0]);
      arm.lower.quaternion.copy(poses[i][1]);
    });
    return true;
  }
  function reset() {
    target = undefined;
    restWeight = 1;
    for (const arm of arms) {
      arm.current = undefined;
      arm.upper.quaternion.copy(arm.rest[0]);
      arm.lower.quaternion.copy(arm.rest[1]);
    }
  }
  command('relaxed');
  return sample(1) ? { command, sample, reset } : null;
}
