import * as THREE from 'three';
import { GLTFLoader } from './vendor/three/GLTFLoader.js';

export async function loadBrace(asset) {
  let gltf;
  try {
    gltf = await new GLTFLoader().loadAsync(new URL(asset, import.meta.url).href);
  } catch (error) {
    if (error.response?.status === 404) return null;
    throw error;
  }
  const root = new THREE.Group(); root.name = 'Knee Brace inspection';
  root.add(gltf.scene);
  const groups = { strap: [], cushion: [], frame: [], retention: [] };
  gltf.scene.traverse(object => {
    if (!object.isMesh) return;
    const id = object.userData.partId;
    if (!Object.hasOwn(groups, id)) throw Error('Unmapped brace component');
    // Each part owns its focus state even when the CAD materials were shared.
    object.material = object.material.clone();
    object.castShadow = true; object.receiveShadow = true;
    groups[id].push(object);
  });
  if (!groups.strap.length || !groups.cushion.length || !groups.frame.length) throw Error('Incomplete brace assembly');
  // Normalize the inspection wrapper, never rewrite the metric CAD geometry.
  const bounds = new THREE.Box3().setFromObject(root);
  const center = bounds.getCenter(new THREE.Vector3());
  const scale = 5.6 / bounds.getSize(new THREE.Vector3()).y;
  root.scale.setScalar(scale); root.position.copy(center.multiplyScalar(-scale));
  root.updateMatrixWorld(true);
  return { root, groups };
}
