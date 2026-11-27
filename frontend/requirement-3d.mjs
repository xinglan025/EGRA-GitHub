import * as THREE from 'three';
import { OrbitControls } from './vendor/three/OrbitControls.js';
import { loadBrace } from './native-brace.mjs?v=legacy-content-1';
import { braceProfile } from './brace-profile.mjs';

const host = document.getElementById('orthosis-canvas');
const fallback = document.getElementById('model-fallback');
const pin = document.getElementById('model-pin');
const page = document.getElementById('case-workbench');
const spin = document.getElementById('model-spin');
const reset = document.getElementById('model-reset');
const partButtons = [...document.querySelectorAll('[data-model-part]')];

document.getElementById('model-title').textContent = braceProfile.title;
document.getElementById('model-provenance').textContent = braceProfile.provenance;
document.getElementById('model-source').textContent = braceProfile.source;
document.getElementById('model-mapping').textContent = braceProfile.mapping;
const modelDownload = document.getElementById('model-download');

async function initializeViewer() {
  // Load/validate the actual assembly before allocating WebGL resources.
  const model = await loadBrace(braceProfile.url);
  if (!model) {
    host.dataset.modelState = 'unavailable';
    host.dataset.highlightedPart = 'none';
    pin.hidden = true;
    fallback.textContent = 'Optional 3D model can be generated locally.';
    fallback.hidden = false;
    document.getElementById('model-part-status').textContent = 'Optional 3D model not loaded';
    return;
  }
  modelDownload.href = braceProfile.url;
  modelDownload.hidden = false;
  const { root, groups } = model;
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.18;
  renderer.domElement.setAttribute('aria-hidden', 'true');
  host.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.OrthographicCamera(-3, 3, 3.6, -3.6, 0.1, 100);
  const home = new THREE.Vector3(8.5, 3.9, 13);
  camera.position.copy(home);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(0, -0.05, 0);
  controls.enablePan = false;
  controls.enableDamping = false;
  controls.minZoom = 0.72;
  controls.maxZoom = 1.9;
  controls.minPolarAngle = 0.4;
  controls.maxPolarAngle = Math.PI - 0.4;
  controls.autoRotateSpeed = 1.2;
  controls.update();
  scene.add(new THREE.HemisphereLight('#ffffff', '#5e727e', 3.1));
  const key = new THREE.DirectionalLight('#fff4e8', 4.2);
  key.position.set(4, 7, 8); key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  key.shadow.camera.left = -5; key.shadow.camera.right = 5;
  key.shadow.camera.top = 6; key.shadow.camera.bottom = -5;
  key.shadow.normalBias = 0.025;
  scene.add(key);
  const rim = new THREE.DirectionalLight('#c3d9ff', 3.0);
  rim.position.set(-4, 3, -5); scene.add(rim);
  scene.add(root);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(14, 14), new THREE.ShadowMaterial({ opacity: 0.13 }));
  floor.rotation.x = -Math.PI / 2; floor.position.y = -2.94;
  floor.receiveShadow = true; scene.add(floor);

  let selectedPart = 'strap';
  let animation = 0;
  let visible = false;
  let disposed = false;
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  const anchors = {};
  for (const id of ['strap','cushion']) {
    const bounds = new THREE.Box3(); groups[id].forEach(object => bounds.expandByObject(object));
    const anchor = bounds.getCenter(new THREE.Vector3()); anchor.z = bounds.max.z + 0.015;
    anchors[id] = anchor;
  }

  function annotate(presentation) {
    if (!presentation.group) { pin.hidden = true; return; }
    const v = anchors[presentation.group].clone().project(camera);
    const w = host.clientWidth, h = host.clientHeight;
    const x = (v.x * 0.5 + 0.5) * w, y = (-v.y * 0.5 + 0.5) * h;
    pin.textContent = presentation.pin;
    pin.hidden = x < 14 || x > w - 14 || y < 14 || y > h - 14 || camera.position.z < 0;
    pin.style.transform = `translate(${x - 14}px, ${y - 14}px)`;
  }
  function render() {
    if (disposed || host.dataset.modelState === 'unavailable') return;
    const presentation = window.CaseAnalysis.currentPartPresentation(selectedPart);
    window.CaseAnalysis.applyPartHighlight(groups,presentation);
    host.dataset.highlightedPart = presentation.group || 'none';
    if (!presentation.group) pin.hidden = true;
    if (!visible) return;
    annotate(presentation); renderer.render(scene, camera);
  }
  function resize() {
    const w = host.clientWidth, h = host.clientHeight;
    visible = w > 0 && h > 0;
    if (!visible) { stopRotation(); render(); return; }
    renderer.setSize(w, h, false);
    // Keep the whole orthosis in the narrow third column at either capture size.
    const aspect = w / h;
    const height = Math.max(6.8, 3.7 / aspect);
    camera.left = -height * aspect / 2; camera.right = height * aspect / 2;
    camera.top = height / 2; camera.bottom = -height / 2;
    camera.updateProjectionMatrix(); render();
  }
  function updatePartStatus() {
    const presentation = window.CaseAnalysis.currentPartPresentation(selectedPart);
    document.getElementById('model-part-status').textContent = presentation.status;
    document.getElementById('model-part-dot').style.background = presentation.group ? '#cd574a' : '#91a0a5';
    document.querySelectorAll('[data-requirement]').forEach(card => card.classList.toggle('is-inspected',card.dataset.requirement === selectedPart));
  }

  function choosePart(id) {
    if (!['strap','cushion','liner'].includes(id)) return;
    selectedPart = id;
    host.dataset.selectedPart = id;
    updatePartStatus();
    partButtons.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.modelPart === id)));
    render();
  }
  function stopRotation() {
    controls.autoRotate = false;
    spin.setAttribute('aria-pressed', 'false');
    spin.setAttribute('aria-label', 'Rotate model automatically');
    cancelAnimationFrame(animation); animation = 0;
  }
  function tick() {
    if (!controls.autoRotate || !visible || document.hidden) return;
    controls.update(); render();
    animation = requestAnimationFrame(tick);
  }
  function resetView() {
    stopRotation(); camera.position.copy(home); camera.zoom = 1;
    controls.target.set(0, -0.05, 0);
    camera.updateProjectionMatrix(); controls.update(); render();
  }
  spin.addEventListener('click', () => {
    if (controls.autoRotate) { stopRotation(); return; }
    controls.autoRotate = true;
    spin.setAttribute('aria-pressed', 'true'); spin.setAttribute('aria-label', 'Pause model rotation');
    tick();
  });
  reset.addEventListener('click', resetView);
  controls.addEventListener('change', render);
  controls.addEventListener('start', stopRotation);
  partButtons.forEach(button => button.addEventListener('click', () => choosePart(button.dataset.modelPart)));
  let startPoint = null;
  renderer.domElement.addEventListener('pointerdown', event => {
    startPoint = [event.clientX, event.clientY];
  });
  renderer.domElement.addEventListener('pointerup', event => {
    if (!startPoint || Math.hypot(event.clientX - startPoint[0], event.clientY - startPoint[1]) > 5) return;
    const box = host.getBoundingClientRect();
    pointer.set((event.clientX - box.left) / box.width * 2 - 1, -(event.clientY - box.top) / box.height * 2 + 1);
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.intersectObject(root, true)[0];
    if (hit?.object.userData.partId) choosePart(hit.object.userData.partId);
  });
  host.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', '+', '=', '-', '0'].includes(event.key)) return;
    event.preventDefault(); stopRotation();
    if (event.key === '0') { resetView(); return; }
    if (['+', '=', '-'].includes(event.key)) {
      camera.zoom = THREE.MathUtils.clamp(camera.zoom * (event.key === '-' ? 0.9 : 1.1), 0.72, 1.9);
      camera.updateProjectionMatrix();
    } else {
      const s = new THREE.Spherical().setFromVector3(camera.position.clone().sub(controls.target));
      if (event.key === 'ArrowLeft') s.theta -= 0.12;
      if (event.key === 'ArrowRight') s.theta += 0.12;
      if (event.key === 'ArrowUp') s.phi -= 0.12;
      if (event.key === 'ArrowDown') s.phi += 0.12;
      s.phi = THREE.MathUtils.clamp(s.phi, 0.4, Math.PI - 0.4);
      camera.position.copy(new THREE.Vector3().setFromSpherical(s).add(controls.target));
    }
    controls.update(); render();
  });
  const resizeObserver = new ResizeObserver(resize); resizeObserver.observe(host);
  const outcomeParts = { selected: 'strap', alternative: 'cushion' };
  const stateObserver = new MutationObserver(records => {
    if (host.dataset.modelState === 'unavailable') return;
    if (!page.classList.contains('state-complete')) stopRotation();
    if (records.some(record => record.attributeName === 'data-active-candidate')) {
      choosePart(outcomeParts[page.dataset.activeCandidate] || 'strap');
    }
    updatePartStatus();
    resize();
  });
  stateObserver.observe(page, { attributes: true, attributeFilter: ['class', 'data-requirement-state', 'data-active-candidate'] });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopRotation(); });
  renderer.domElement.addEventListener('webglcontextlost', event => {
    event.preventDefault(); stopRotation(); pin.hidden = true;
    host.dataset.modelState = 'unavailable';
    host.dataset.highlightedPart = 'none';
    document.getElementById('model-part-status').textContent = '3D view unavailable';
    document.getElementById('model-part-dot').style.background = '#91a0a5';
    document.querySelectorAll('[data-requirement].is-inspected').forEach(card => card.classList.remove('is-inspected'));
    fallback.textContent = '3D view interrupted. Reload to restore.'; fallback.hidden = false;
    [spin, reset, ...partButtons].forEach(button => { button.disabled = true; });
  });
  window.addEventListener('pagehide', event => {
    stopRotation();
    // A cached page may be restored with this same live renderer and controls.
    if (event.persisted) return;
    disposed = true; resizeObserver.disconnect(); stateObserver.disconnect();
    controls.dispose();
    root.traverse(object => { if (object.isMesh) { object.geometry.dispose(); object.material.dispose(); } });
    floor.geometry.dispose(); floor.material.dispose(); renderer.dispose();
  });
  [spin, reset, ...partButtons].forEach(button => { button.disabled = false; });
  fallback.hidden = true; host.dataset.modelState = 'ready';
  choosePart(outcomeParts[page.dataset.activeCandidate] || 'strap'); resize();
}

try { await initializeViewer(); }
catch (error) {
  host.dataset.modelState = 'unavailable'; host.dataset.highlightedPart = 'none'; pin.hidden = true;
  fallback.textContent = '3D view unavailable in this browser.';
  fallback.hidden = false;
  console.warn('Orthosis viewer unavailable:', error.message);
}
