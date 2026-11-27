import * as THREE from 'three';
import { GLTFLoader } from './vendor/three/GLTFLoader.js';

export const PARTS = {
  strap: { label: 'Medial strap', status: '01 Strap · Preload ↓', anchor: [0, 1, 1] },
  cushion: { label: 'Medial cushion pad', status: '02 Cushion pad · Contact area ↑' },
  frame: { label: 'Main frame', status: 'Fixed · geometry unchanged' },
  retention: { label: 'Retention strap', status: 'Retention strap · not targeted' },
};

export async function loadBrace() {
  const modelUrl = new URL('./assets/models/knee-brace-synthetic.glb', import.meta.url);
  const response = await fetch(modelUrl);
  if (response.status === 404) return null;
  if (!response.ok) throw Error('Could not load optional schematic brace');
  const gltf = await new GLTFLoader().parseAsync(await response.arrayBuffer(), new URL('./', modelUrl).href);
  const root = new THREE.Group(); root.name = 'Knee Brace inspection';
  root.add(gltf.scene);
  const groups = { strap: [], cushion: [], frame: [], retention: [] };
  let target;
  gltf.scene.traverse(object => {
    if (!object.isMesh) return;
    const id = object.userData.partId;
    if (!groups[id]) throw Error('Unmapped schematic component');
    // Each part owns its focus state even when the CAD materials were shared.
    object.material = object.material.clone();
    object.castShadow = true; object.receiveShadow = true;
    groups[id].push(object);
    if (id === 'strap') target = object;
  });
  if (!target || !groups.cushion.length || !groups.frame.length) throw Error('Incomplete schematic brace');
  // Fit the schematic to the inspection camera without changing mesh proportions.
  const bounds = new THREE.Box3().setFromObject(root);
  const center = bounds.getCenter(new THREE.Vector3());
  const scale = 5.6 / bounds.getSize(new THREE.Vector3()).y;
  root.scale.setScalar(scale); root.position.copy(center.multiplyScalar(-scale));
  root.updateMatrixWorld(true);
  const targetBounds = new THREE.Box3().setFromObject(target);
  const anchor = targetBounds.getCenter(new THREE.Vector3());
  anchor.z = targetBounds.max.z + 0.015;
  PARTS.strap.anchor = anchor.toArray();
  return { root, groups, materials: { target: target.material } };
}
