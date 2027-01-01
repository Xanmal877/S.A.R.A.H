import { Box3, Color, Group, HemisphereLight, PerspectiveCamera, Scene, Vector3, WebGLRenderer } from 'three';
import { VRMUtils } from '@pixiv/three-vrm';
import { loadLocalVrm } from './local-vrm.js';
import { bindArms, bindExpressions, controls } from './controls.js';
import { seatRig } from './seat-rig.js';
import { upperBodyRig } from './upper-body-rig.js';

const file = document.querySelector('#file');
const status = document.querySelector('#load-status');
const canvas = document.querySelector('#stage');

function preview(renderer) {
  const scene = new Scene();
  scene.background = new Color('#212938');
  scene.add(new HemisphereLight(0xffffff, 0x949cab, 2.4));
  const camera = new PerspectiveCamera(38, 1, 0.01, 100);
  camera.position.set(2.8, 1.65, 4.9);
  camera.lookAt(0, 0.8, 0);
  const render = () => {
    camera.aspect = Math.max(1, canvas.clientWidth) / Math.max(1, canvas.clientHeight);
    camera.zoom = Math.min(1, camera.aspect / 0.85);
    camera.updateProjectionMatrix();
    renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
    renderer.render(scene, camera);
  };
  new ResizeObserver(render).observe(canvas);
  return { scene, render };
}

function frameBody(vrm) {
  const bounds = new Box3().setFromObject(vrm.scene, true);
  const height = bounds.max.y - bounds.min.y;
  if (!Number.isFinite(height) || height <= 0) throw new Error('VRM has no usable mesh bounds');
  const center = bounds.getCenter(new Vector3());
  const body = new Group();
  body.scale.setScalar(1.6 / height);
  body.position.set(-center.x, -bounds.min.y, -center.z).multiplyScalar(body.scale.x);
  body.add(vrm.scene);
  return body;
}

function bindFilePicker(stage) {
  let active;
  controls(stage, () => active);
  file.addEventListener('change', async () => {
    const chosen = file.files[0];
    file.value = '';
    if (!chosen) return;
    file.disabled = true;
    status.textContent = 'Loading local VRM…';
    let vrm;
    try {
      vrm = await loadLocalVrm(chosen);
      const body = frameBody(vrm);
      const bone = name => vrm.humanoid.getNormalizedBoneNode(name);
      const seat = seatRig(body, bone);
      const arms = upperBodyRig(body, bone);
      if (arms) vrm.humanoid.update();
      if (active) {
        active.cancelArms();
        stage.scene.remove(active.body);
        VRMUtils.deepDispose(active.body);
      }
      stage.scene.add(body);
      active = { body, vrm, seat, cancelArms: bindArms(arms, vrm.humanoid, stage.render) };
      bindExpressions(vrm.expressionManager, stage.render);
      document.querySelector('#receipt').textContent = seat ? 'No contact command issued.' : 'Seating unsupported by this rig.';
      status.textContent = arms ? 'VRM loaded. Displaying relaxed arms.' : 'VRM loaded. Displaying its rest pose.';
      stage.render();
    } catch (error) {
      if (vrm && active?.vrm !== vrm) VRMUtils.deepDispose(vrm.scene);
      status.textContent = `${active && active.vrm !== vrm ? 'Previous VRM retained. ' : ''}${error.message}`;
    } finally {
      file.disabled = false;
    }
  });
}

try {
  const renderer = new WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  bindFilePicker(preview(renderer));
} catch {
  file.disabled = true;
  status.textContent = 'WebGL 2 is unavailable.';
}
