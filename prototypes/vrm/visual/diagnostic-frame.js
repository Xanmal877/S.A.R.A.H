import {
  ArrowHelper, CylinderGeometry, Group, Mesh, MeshBasicMaterial, OrthographicCamera,
  Scene, SphereGeometry, Vector3, WebGLRenderer,
} from 'three';
import { loadLocalVrm } from './local-vrm.js';
import { seatRig } from './seat-rig.js';
import { upperBodyRig } from './upper-body-rig.js';
import { walkRig } from './walk-rig.js';
import { attentionRig } from './attention-rig.js';
import { reclineRig } from './recline-rig.js';

const width = 192;
const height = 256;
const pixelsPerUnit = 100;
const contactY = 160;
const pngPrefix = 'data:image/png;base64,';
const up = new Vector3(0, 1, 0);
const chains = [
  ['hips', 'spine', 'chest', 'neck', 'head'],
  ...['left', 'right'].flatMap(side => [
    ['chest', ...['UpperArm', 'LowerArm', 'Hand'].map(joint => side + joint)],
    ['hips', ...['UpperLeg', 'LowerLeg', 'Foot'].map(joint => side + joint)],
  ]),
];

function diagnosticView(bone) {
  const canvas = document.createElement('canvas');
  const context = canvas.getContext('webgl2', { alpha: true, antialias: true, preserveDrawingBuffer: true });
  if (!context) throw new Error('WebGL2 unavailable');
  const renderer = new WebGLRenderer({ canvas, context, alpha: true });
  renderer.setSize(width, height, false);
  renderer.setClearColor(0, 0);

  const halfWidth = width / (2 * pixelsPerUnit);
  const camera = new OrthographicCamera(-halfWidth, halfWidth,
    contactY / pixelsPerUnit, (contactY - height) / pixelsPerUnit, 0.1, 20);
  camera.position.set(3, 1.4, 5);
  camera.lookAt(0, 0, 0);
  const side = camera.clone();
  side.top = 224 / pixelsPerUnit;
  side.bottom = (224 - height) / pixelsPerUnit;
  side.position.set(-5, 0, 0);
  side.lookAt(0, 0, 0);
  side.updateProjectionMatrix();
  const scene = new Scene();
  const jointShape = new SphereGeometry(0.029, 12, 8);
  const segmentShape = new CylinderGeometry(0.012, 0.012, 1, 8, 1);
  const jointColors = ['#f4bd5f', '#ff596a', '#5de1f9'].map(color => new MeshBasicMaterial({ color }));
  const segmentColor = new MeshBasicMaterial({ color: '#797f9e' });
  const names = [...new Set(chains.flat())];
  const joints = new Map(names.map(name => {
    const node = bone(name);
    if (!node) throw new Error(`Missing diagnostic bone: ${name}`);
    const marker = new Mesh(jointShape, jointColors[name.endsWith('LowerLeg') ? 1 : name.endsWith('Foot') ? 2 : 0]);
    scene.add(marker);
    return [name, { node, marker }];
  }));
  const segments = chains.flatMap(chain => chain.slice(1).map((name, i) => {
    const marker = new Mesh(segmentShape, segmentColor);
    scene.add(marker);
    return { a: joints.get(chain[i]).marker.position, b: joints.get(name).marker.position, marker };
  }));
  const origin = new Vector3();
  const direction = new Vector3();
  const ray = new ArrowHelper(up, origin, 0.32, 0x70ff97, 0.08, 0.06);
  scene.add(ray);
  return (contact, standing = false, gaze = null) => {
    // Translate the drawn bone samples, not the rig or its world-space receipt.
    origin.set(contact.x, contact.y, contact.z);
    for (const { node, marker } of joints.values()) node.getWorldPosition(marker.position).sub(origin);
    for (const { a, b, marker } of segments) {
      direction.subVectors(b, a);
      marker.scale.y = direction.length();
      marker.position.addVectors(a, b).multiplyScalar(0.5);
      marker.quaternion.setFromUnitVectors(up, direction.normalize());
    }
    if (context.isContextLost()) throw new Error('Diagnostic WebGL2 context lost');
    ray.visible = Boolean(gaze);
    if (gaze) {
      ray.position.copy(joints.get('head').marker.position);
      ray.setDirection(direction.set(gaze.x, gaze.y, gaze.z));
    }
    renderer.render(scene, standing ? side : camera);
    const png = canvas.toDataURL('image/png');
    if (context.isContextLost() || !png.startsWith(pngPrefix)) throw new Error('Diagnostic PNG unavailable');
    return png.slice(pngPrefix.length);
  };
}

function attentionControl(rig, draw, humanoid) {
  let target = null;
  let gaze = null;
  function reset() {
    const pose = target && rig.reset();
    target = gaze = null;
    return pose ? { op: 'reset', status: 'completed', gaze: pose.gaze } : { op: 'reset', status: 'ignored' };
  }
  function sample(op, { yaw, pitch, t }, contact) {
    if (!rig) return { op, status: 'unsupported' };
    if (!target || target.op !== op || target.yaw !== yaw || target.pitch !== pitch) {
      if (!rig.command(op, yaw, pitch)) return { op, status: 'ignored' };
      target = { op, yaw, pitch };
    }
    const pose = rig.sample(t);
    if (!pose) return { op, status: 'unsupported' };
    humanoid.update();
    gaze = pose.gaze;
    return { op, status: 'completed', ...pose, frame: draw(contact ?? pose.origin, !contact, gaze) };
  }
  return { sample, reset, get gaze() { return gaze; } };
}

function motionControl(body, bone, arms, draw, humanoid) {
  const walk = walkRig(body, bone);
  const recline = reclineRig(body, bone);
  // Center the entire supine span without moving the floor during the descent.
  const centered = origin => ({ ...origin, z: origin.z - .315 });
  const y = name => bone(name).getWorldPosition(new Vector3()).y;
  let active = null;
  function stretch(step) {
    if (!active) arms.command('stretch');
    if (!arms.sample(1 - Math.abs(step - 24) / 24)) return null;
    const handHeight = Math.min(y('leftHand'), y('rightHand')) - y('head');
    const grounded = ['leftFoot', 'rightFoot'].every(name => Math.abs(y(name) - .03) < 1e-6);
    return grounded && Number.isFinite(handHeight) ? { handHeight, origin: body.position } : null;
  }
  function visit(op, step) {
    if (op === 'walk') {
      const pose = walk?.sample(step / 48);
      return pose && { origin: pose.origin, distance: pose.distance };
    }
    if (op === 'stretch') return stretch(step);
    const pose = recline?.sample(1 - Math.abs(step - 24) / 24);
    if (!pose?.support.length) return null;
    return { origin: centered(pose.origin), headHeight: pose.head.y - pose.origin.y,
      hipHeight: pose.hips.y - pose.origin.y };
  }
  function request(op, data) {
    const ignored = { op, status: 'ignored' };
    const unsupported = { op, status: 'unsupported' };
    if (op === 'leave' && active?.id === data.id && active.op !== 'recline') {
      if (active.op === 'walk') walk.reset();
      else if (active.op === 'rest') recline.reset();
      else if (!arms.command('relaxed') || !arms.sample(1)) return unsupported;
      active = null;
      return { op, status: 'completed', id: data.id };
    }
    if (op === 'reset' && active?.op === 'recline') {
      recline.reset();
      active = null;
      return { op, status: 'completed' };
    }
    if (active && active.op !== op) return ignored;
    if (op === 'recline') {
      const pose = recline?.sample(data.t);
      if (!pose) return unsupported;
      active = { op };
      humanoid.update();
      return { op, status: 'completed', ...pose, frame: draw(centered(pose.origin), true) };
    }
    if (!['walk', 'stretch', 'rest'].includes(op)) return ignored;
    const { id, step } = data;
    if (active ? active.id !== id : step !== 0) return ignored;
    const pose = visit(op, step);
    if (!pose) return unsupported;
    active = { op, id };
    humanoid.update();
    const { origin, ...measured } = pose;
    return { op, id, step, status: 'completed', ...measured, grounded: true, frame: draw(origin, true) };
  }
  return { request, get active() { return active !== null; } };
}

// Only the fixed fixture bytes go to the loader; requests cannot select assets or code.
globalThis.initDiagnosticFrame = async bytes => {
  const vrm = await loadLocalVrm(new File([Uint8Array.from(bytes)], 'diagnostic.vrm'));
  const body = new Group();
  body.add(vrm.scene);
  const bone = name => vrm.humanoid.getNormalizedBoneNode(name);
  const seat = seatRig(body, bone);
  if (!seat) throw new Error('Synthetic VRM has no usable seat rig');
  const arms = upperBodyRig(body, bone);
  if (!arms) throw new Error('Synthetic VRM has no usable arm rig');
  vrm.humanoid.update();
  const draw = diagnosticView(bone);
  const motion = motionControl(body, bone, arms, draw, vrm.humanoid);
  const attention = attentionControl(attentionRig(body, bone), draw, vrm.humanoid);
  let contact = null;
  globalThis.diagnosticFrameRequest = ({ op, ledge }) => {
    if (motion.active || ['walk', 'stretch', 'rest', 'leave', 'recline'].includes(op)) {
      return contact || attention.gaze ? { op, status: 'ignored' } : motion.request(op, ledge);
    }
    if (op === 'reset') return attention.reset();
    if (op === 'turn' || op === 'look') return attention.sample(op, ledge, contact);
    if (attention.gaze && (!contact || op === 'sit')) return { op, status: 'ignored' };
    if (op === 'release') {
      attention.reset();
      contact = null;
      return seat.release();
    }
    const result = seat[op](ledge, ledge ? (typeof ledge.width === 'number' ? ledge.width / 2 : NaN) : undefined);
    if (result.status === 'lost-support') {
      attention.reset();
      contact = null;
    }
    if (result.status !== 'completed') return result;
    contact = result.contact;
    return { ...result, frame: draw(contact, false, attention.gaze) };
  };
};
