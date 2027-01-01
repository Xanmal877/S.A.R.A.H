import { LoadingManager } from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';

const maxBytes = 64 * 1024 * 1024;

export function inspectVrm(bytes) {
  if (bytes.byteLength < 20 || bytes.byteLength > maxBytes) throw new Error('Invalid VRM size');
  const header = new DataView(bytes);
  const jsonSize = header.getUint32(12, true);
  if (header.getUint32(0, true) !== 0x46546c67 || header.getUint32(4, true) !== 2 ||
      header.getUint32(8, true) !== bytes.byteLength || header.getUint32(16, true) !== 0x4e4f534a ||
      !jsonSize || jsonSize > bytes.byteLength - 20) throw new Error('Expected a binary glTF 2.0 VRM');
  const json = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 20, jsonSize)));
  if (!json?.extensions?.VRM && !json?.extensions?.VRMC_vrm) throw new Error('No VRM extension');
  for (const entry of [...(json.buffers ?? []), ...(json.images ?? [])]) {
    if (entry.uri !== undefined && !/^data:[^,]*,/i.test(entry.uri)) {
      throw new Error('VRM references non-embedded resources');
    }
  }
}

export async function loadLocalVrm(file) {
  if (!/\.vrm$/i.test(file.name) || file.size > maxBytes) throw new Error('Select a .vrm up to 64 MiB');
  const bytes = await file.arrayBuffer();
  inspectVrm(bytes);
  const manager = new LoadingManager().setURLModifier(url => {
    if (!/^(?:blob:|data:)/i.test(url)) throw new Error('External asset URI blocked');
    return url;
  });
  const loader = new GLTFLoader(manager).register(parser => new VRMLoaderPlugin(parser));
  const { userData: { vrm }, scene } = await loader.parseAsync(bytes, '');
  if (!vrm) {
    VRMUtils.deepDispose(scene);
    throw new Error('VRM plugin could not read this model');
  }
  VRMUtils.rotateVRM0(vrm);
  return vrm;
}
