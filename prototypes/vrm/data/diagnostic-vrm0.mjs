// An importer fixture: named humanoid nodes and one non-displayed triangle.
export function diagnosticVrm0() {
  const nodes = [];
  const humanBones = [];
  function bone(name, parent, x, y) {
    const node = nodes.length;
    nodes.push({ name, translation: [x, y, 0] });
    if (parent !== null) (nodes[parent].children ??= []).push(node);
    humanBones.push({ bone: name, node, useDefaultValues: true });
    return node;
  }

  const hips = bone('hips', null, 0, 0.9);
  const spine = bone('spine', hips, 0, 0.2);
  const chest = bone('chest', spine, 0, 0.15);
  const neck = bone('neck', chest, 0, 0.2);
  bone('head', neck, 0, 0.14);
  for (const [side, sign] of [['left', 1], ['right', -1]]) {
    const thigh = bone(`${side}UpperLeg`, hips, sign * 0.13, 0);
    const shin = bone(`${side}LowerLeg`, thigh, 0, -0.41);
    bone(`${side}Foot`, shin, 0, -0.46);
    const arm = bone(`${side}UpperArm`, chest, sign * 0.17, 0.13);
    const forearm = bone(`${side}LowerArm`, arm, sign * 0.27, 0);
    bone(`${side}Hand`, forearm, sign * 0.27, 0);
  }

  const positions = [-0.2, 0, 0, 0.2, 0, 0, 0, 1.65, 0];
  const bin = Buffer.alloc(positions.length * 4);
  positions.forEach((v, i) => bin.writeFloatLE(v, i * 4));
  const mesh = nodes.push({ mesh: 0 }) - 1;
  const doc = {
    asset: { version: '2.0' }, scene: 0, scenes: [{ nodes: [hips, mesh] }], nodes,
    meshes: [{ primitives: [{ attributes: { POSITION: 0 } }] }],
    buffers: [{ byteLength: bin.length }], bufferViews: [{ buffer: 0, byteLength: bin.length }],
    accessors: [{ bufferView: 0, componentType: 5126, count: 3, type: 'VEC3', min: [-0.2, 0, 0], max: [0.2, 1.65, 0] }],
    extensionsUsed: ['VRM'], extensions: { VRM: {
      specVersion: '0.0', meta: { title: 'Diagnostic rig', author: 'S.A.R.A.H. fixture', texture: -1, licenseName: 'CC0' },
      humanoid: { humanBones },
      blendShapeMaster: { blendShapeGroups: [{ name: 'A', presetName: 'a', binds: [], materialValues: [] }] },
    } },
  };
  const json = Buffer.from(JSON.stringify(doc));
  const jsonSize = Math.ceil(json.length / 4) * 4;
  const glb = Buffer.alloc(28 + jsonSize + bin.length, 0x20);
  [0x46546c67, 2, glb.length, jsonSize, 0x4e4f534a].forEach((v, i) => glb.writeUInt32LE(v, i * 4));
  json.copy(glb, 20);
  glb.writeUInt32LE(bin.length, 20 + jsonSize);
  glb.writeUInt32LE(0x004e4942, 24 + jsonSize);
  bin.copy(glb, 28 + jsonSize);
  return glb;
}
