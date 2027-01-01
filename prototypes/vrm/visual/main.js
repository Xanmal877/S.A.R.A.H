import { Box3, Color, Group, HemisphereLight, PerspectiveCamera, Scene, Vector3, WebGLRenderer } from 'three';
import { VRMUtils } from '@pixiv/three-vrm';
import { loadLocalVrm } from './local-vrm.js';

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
  let body;
  file.addEventListener('change', async () => {
    const chosen = file.files[0];
    file.value = '';
    if (!chosen) return;
    file.disabled = true;
    status.textContent = 'Loading local VRM…';
    let vrm;
    try {
      vrm = await loadLocalVrm(chosen);
      const next = frameBody(vrm);
      if (body) {
        stage.scene.remove(body);
        VRMUtils.deepDispose(body);
      }
      body = next;
      stage.scene.add(body);
      status.textContent = 'VRM loaded. Displaying its rest pose.';
      stage.render();
    } catch (error) {
      if (vrm && vrm.scene.parent !== body) VRMUtils.deepDispose(vrm.scene);
      status.textContent = `${body ? 'Previous VRM retained. ' : ''}${error.message}`;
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
