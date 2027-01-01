import { Quaternion, Vector3 } from 'three';

const up = new Vector3(0, 1, 0);
const down = new Vector3(0, -1, 0);
const left = new Vector3(1, 0, 0);
const radians = Math.PI / 180;
const world = node => node.getWorldPosition(new Vector3());
const yawRotation = angle => new Quaternion().setFromAxisAngle(up, angle);
const smooth = t => t * t * (3 - 2 * t);

// Only the diagnostic's normalized, straight, symmetric standing bind. Work in
// the hips parent's frame: rotateVRM0 sits above it and turns local -Z to +Z.
function bind(body, getBone) {
  if (!body?.isObject3D || typeof getBone !== 'function') return null;
  const [hips, spine, chest, neck, head] = ['hips', 'spine', 'chest', 'neck', 'head'].map(getBone);
  const legs = ['left', 'right'].map(side => ['UpperLeg', 'LowerLeg', 'Foot'].map(key => getBone(side + key)));
  const joints = [hips, spine, chest, neck, head, ...legs.flat()];
  if (joints.some(node => !node?.isObject3D || !node.matrixAutoUpdate ||
      !node.position.toArray().every(Number.isFinite) || !node.quaternion.equals(new Quaternion()) ||
      !node.scale.equals(new Vector3(1, 1, 1)))) return null;
  if (hips === body || !body.getObjectById(hips.id) || spine.parent !== hips || chest.parent !== spine ||
      neck.parent !== chest || head.parent !== neck || head.position.y <= 0 || neck.position.y <= 0) return null;
  const rotation = hips.getWorldQuaternion(new Quaternion());
  const base = world(body);
  if (!(up.clone().applyQuaternion(rotation).distanceTo(up) < 1e-7 &&
      hips.getWorldScale(new Vector3()).distanceTo(new Vector3(1, 1, 1)) < 1e-7 &&
      world(hips).distanceTo(base.clone().addScaledVector(up, 0.9)) < 1e-6)) return null;
  for (const [i, [thigh, shin, foot]] of legs.entries()) {
    if (thigh.parent !== hips || shin.parent !== thigh || foot.parent !== shin ||
        thigh.position.distanceTo(left.clone().multiplyScalar(i ? -0.13 : 0.13)) > 1e-6 ||
        shin.position.distanceTo(down.clone().multiplyScalar(0.41)) > 1e-6 ||
        foot.position.distanceTo(down.clone().multiplyScalar(0.46)) > 1e-6) return null;
  }
  return { body, hips, neck, head, legs, center: hips.position.clone(), rotation, base };
}

// Share the net rotation without applying pitch in two different yaw frames.
function look({ neck, head }, yaw, pitch) {
  if (!yaw && !pitch) {
    neck.quaternion.identity();
    head.quaternion.identity();
    return;
  }
  const aim = yawRotation(yaw * radians).multiply(new Quaternion().setFromAxisAngle(left, pitch * radians));
  neck.quaternion.identity().slerp(aim, 0.35);
  head.quaternion.copy(neck.quaternion).invert().multiply(aim);
}

// Five alternating swings bracketed by double-support transfers. Travel on a
// circular arc, not a chord through the other leg. The final step gathers.
function footprint([thigh, shin, foot], i, phase) {
  let angle = 0;
  let lift = 0;
  for (let step = i ? 1 : 2; step <= 5; step += 2) {
    const u = Math.min(1, Math.max(0, phase - (2 * step - 1)));
    angle += (Math.min(step, 4) * Math.PI / 4 - angle) * smooth(u);
    if (u > 0 && u < 1) lift = 0.055 * Math.sin(Math.PI * u) ** 2;
  }
  const orientation = yawRotation(angle);
  const offset = thigh.position.clone().applyQuaternion(orientation);
  const length = -shin.position.y - foot.position.y;
  return { offset, orientation, lift, length };
}

// Solve in the ankle's heading. Tilt the whole bent chain onto the hip-ankle
// ray, then cancel both rotations at the ankle to keep even the sole planted.
function placeLeg([thigh, shin, foot], { ray, orientation }, pelvis) {
  const a = -shin.position.y;
  const b = -foot.position.y;
  const reach = ray.length();
  const bend = Math.acos(Math.min(1, (reach * reach - a * a - b * b) / (2 * a * b)));
  const flex = Math.atan2(b * Math.sin(bend), a + b * Math.cos(bend));
  const direction = ray.normalize().applyQuaternion(orientation.clone().invert());
  const tilt = new Quaternion().setFromUnitVectors(down, direction);
  thigh.quaternion.copy(pelvis).invert().multiply(orientation).multiply(tilt);
  thigh.rotateX(flex);
  shin.quaternion.setFromAxisAngle(left, -bend);
  foot.quaternion.copy(pelvis).multiply(thigh.quaternion).multiply(shin.quaternion).invert().multiply(orientation);
}

function turn(rig, t) {
  const { hips, legs, center } = rig;
  hips.position.copy(center);
  if (t === 0 || t === 1) {
    hips.quaternion.set(0, t, 0, 1 - t);
    for (const node of legs.flat()) node.quaternion.identity();
    return;
  }
  const phase = 11 * t;
  const feet = legs.map((leg, i) => footprint(leg, i, phase));
  const transfer = Math.floor(phase / 2);
  const blend = smooth(Math.min(1, phase - 2 * transfer));
  const from = transfer === 0 ? new Vector3() : feet[(transfer + 1) % 2].offset;
  const to = transfer === 5 ? new Vector3() : feet[transfer % 2].offset;
  const shift = from.clone().lerp(to, blend).multiplyScalar(0.72);
  // Ease in/out over the first and last step; keep rotating through handovers.
  const travel = phase < 2 ? phase ** 2 / 4 : phase > 9 ? 9 - (11 - phase) ** 2 / 4 : phase - 1;
  hips.quaternion.setFromAxisAngle(up, Math.PI * travel / 9);
  let drop = 0;
  for (const [i, target] of feet.entries()) {
    const socket = legs[i][0].position.clone().applyQuaternion(hips.quaternion).add(shift);
    target.ray = target.offset.clone().sub(socket);
    const { length, lift } = target;
    drop = Math.max(drop, length - lift - Math.sqrt(length ** 2 - target.ray.lengthSq()));
  }
  drop += 0.012 * smooth(Math.min(1, phase, 11 - phase));
  hips.position.add(shift).y -= drop;
  for (const [i, target] of feet.entries()) {
    target.ray.y = drop + target.lift - target.length;
    placeLeg(legs[i], target, hips.quaternion);
  }
}

// Don't overwrite another rig's placement. A seated look can follow a moving
// ledge, but the thigh must be horizontal and the shin vertical on both sides.
function stance({ body, hips, legs, base, rotation }) {
  const lower = [hips, ...legs.flat()];
  const expected = lower.map(node => node.quaternion.clone());
  const position = hips.position.clone();
  function available(seatAllowed) {
    if (!hips.position.equals(position) ||
        !(hips.parent.getWorldQuaternion(new Quaternion()).angleTo(rotation) < 1e-6)) return false;
    if (world(body).distanceTo(base) < 1e-7 &&
        lower.every((node, i) => node.quaternion.equals(expected[i]))) return true;
    return seatAllowed && hips.quaternion.equals(expected[0]) && legs.every(([thigh, shin, foot]) => {
      const knee = world(shin);
      return Math.abs(knee.y - world(thigh).y) < 1e-6 &&
        world(foot).sub(knee).normalize().distanceTo(down) < 1e-6;
    });
  }
  function capture() {
    position.copy(hips.position);
    lower.forEach((node, i) => expected[i].copy(node.quaternion));
  }
  return { available, capture };
}

function measure({ body, head, legs }) {
  head.updateWorldMatrix(true, false);
  const gaze = new Vector3(0, 0, -1).transformDirection(head.matrixWorld);
  const [left, right] = legs.map(leg => world(leg[2]));
  return { origin: { ...world(body) }, gaze: { ...gaze }, left: { ...left }, right: { ...right } };
}

// Bind after upperBodyRig. Positive yaw looks right (+world X after rotateVRM0),
// positive pitch up, in degrees. Reset between modes and before another motion
// takes the legs. Look owns only neck/head, including during seatRig.follow().
export function attentionRig(body, getBone) {
  const rig = bind(body, getBone);
  if (!rig) return null;
  const { available, capture } = stance(rig);
  let mode;
  let current = [0, 0];
  let start, end;
  function command(name, yaw, pitch) {
    if ((mode && mode !== name) || !available(name === 'look')) return false;
    if (name === 'look') {
      if (![yaw, pitch].every(Number.isFinite) || Math.abs(yaw) > 60 || Math.abs(pitch) > 30) return false;
      start = current;
      end = [yaw, pitch];
    } else if (name !== 'turn' || yaw !== undefined || pitch !== undefined) return false;
    mode = name;
    return true;
  }
  function sample(t) {
    if (!mode || !Number.isFinite(t) || t < 0 || t > 1 || !available(mode === 'look')) return null;
    if (mode === 'turn') {
      turn(rig, t);
      capture();
      current = [26 * smooth(Math.min(1, 5 * t, 3 * (1 - t))), 0];
    } else current = start.map((a, i) => a * (1 - smooth(t)) + end[i] * smooth(t));
    look(rig, ...current);
    return measure(rig);
  }
  function reset() {
    if (mode === 'turn') {
      if (!available(false)) return null;
      turn(rig, 0);
      capture();
    }
    mode = undefined;
    current = [0, 0];
    look(rig, ...current);
    return measure(rig);
  }
  return { command, sample, reset };
}
