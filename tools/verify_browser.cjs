'use strict';

// Requires Playwright and installed Chrome. Run from the workspace with a demo directory as argument.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {existsSync} = require('node:fs');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {once} = require('node:events');
const {chromium} = require('playwright');

async function check(directory) {
  const project = path.resolve(directory);
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(), 'egra-browser-'));
  const python = process.env.EGRA_TEST_PYTHON || path.join(project, '.venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const datasets = existsSync(path.join(project, 'datasets', 'manifest.json'))
    ? path.join(project, 'datasets') : path.join(temporary, 'datasets');
  const server = spawn(python, ['-m', 'uvicorn', 'egra_core.main:app', '--host', '127.0.0.1', '--port', '0', '--no-use-colors'], {
    cwd: project, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'],
    env: {...process.env, PYTHONPATH: path.join(project, 'backend'), EGRA_DB_PATH: path.join(temporary, 'runs.db'),
      EGRA_DATA_ROOT: datasets, PYTHONDONTWRITEBYTECODE: '1'},
  });
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      let startup = '';
      const timer = setTimeout(() => reject(Error('Uvicorn did not become ready: ' + startup)), 60000);
      server.once('error', error => { clearTimeout(timer); reject(error); });
      server.once('exit', code => { clearTimeout(timer); reject(Error('Uvicorn exit ' + code + ': ' + startup)); });
      server.stderr.on('data', data => {
        startup = (startup + data).slice(-4096);
        const match = startup.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if (match) { clearTimeout(timer); resolve(match[1]); }
      });
    });
    browser = await chromium.launch({channel: 'chrome', headless: true,
      args: ['--enable-unsafe-swiftshader', '--use-angle=swiftshader']});
    const context = await browser.newContext({viewport: {width: 1440, height: 900}, acceptDownloads: true});
    const page = await context.newPage();
    const errors = [];
    context.on('weberror', fault => errors.push(String(fault.error())));
    const local = existsSync(path.join(project, 'frontend/assets/models/knee-brace-cad.glb'));
    const asset = local ? 'knee-brace-cad.glb' : 'knee-brace-synthetic.glb';
    const hasModel = existsSync(path.join(project, 'frontend/assets/models', asset));
    const ready = p => p.waitForFunction(() => window.LiveWorkflow?.state.connected &&
      !window.LiveWorkflow.state.busy && ['ready','unavailable'].includes(document.querySelector('#orthosis-canvas').dataset.modelState));
    async function panel(p, selector, open) {
      const control = p.locator(selector);
      if (await control.getAttribute('aria-expanded') !== String(open)) await control.click();
    }
    async function run(id) {
      if (await page.locator('#case-select').inputValue() !== id) {
        await panel(page, '#session-switcher', true);
        await page.locator('#case-select').selectOption(id);
        await panel(page, '#session-switcher', false);
      }
      await page.locator('#analysis-trigger').click();
      await page.waitForFunction(id => window.LiveWorkflow.state.run?.case_id === id && !window.LiveWorkflow.state.busy, id);
      return page.evaluate(() => window.LiveWorkflow.state.run);
    }
    async function decision(p, button, expected) {
      await panel(p, '.trace-trigger', true);
      await p.locator(button).click();
      await p.waitForFunction(d => window.LiveWorkflow.state.run?.confirmation?.decision === d &&
        !window.LiveWorkflow.state.busy, expected);
    }

    async function checkRiskAndReview(run, consistency, evidenceReview, runReview) {
      const event = run.evidence_contract;
      assert.equal(event.schema_version, 3);
      const face = event.observations.FACE_PSPI;
      assert.equal(event.reliability.facial_quality, face?.quality ?? null);
      if (face?.representative_frame) {
        const slot = face.representative_frame.media_slot;
        const response = await page.request.get(url + '/api/runs/' + run.run_id + '/media/' + slot);
        assert.equal(response.status(), 200);
        assert.match(response.headers()['content-type'], /^image\//);
      }
      assert.equal(event.reliability.consistency, consistency);
      assert.equal(event.reliability.risk, false);
      assert.equal(event.reliability.review_required, evidenceReview);
      assert.equal(run.review_required, runReview);
      const modalLabel = page.locator('[data-reliability="1"] span');
      const riskLabel = page.locator('[data-reliability="2"] span');
      assert.ok(await riskLabel.isVisible());
      assert.equal(await modalLabel.innerText(), consistency[0].toUpperCase() + consistency.slice(1));
      assert.equal(await riskLabel.innerText(), 'Not flagged');
      await panel(page, '.trace-trigger', true);
      const brief = page.locator('#evidence-brief');
      const summary = brief.locator('..').locator(':scope > summary');
      await summary.click();
      assert.ok(await brief.isVisible());
      const review = brief.getByText('Run review required', {exact: true});
      assert.equal(await review.isVisible(), runReview);
      await summary.click();
      await panel(page, '.trace-trigger', false);
    }

    // Read the same origin through Chrome's network stack, as the workbench does.
    const readJson = endpoint => page.evaluate(async path => {
      const response = await fetch(path, {cache: 'no-store'});
      if (!response.ok) throw Error(`GET ${path} returned ${response.status}`);
      return response.json();
    }, endpoint);
    async function checkSavedCase(run, review) {
      const endpoint = '/api/runs/' + run.run_id;
      const stored = await readJson(endpoint);
      assert.equal(stored.confirmation?.decision, review);
      const events = await readJson(endpoint + '/events');
      assert.deepEqual(events.events, stored.stages);
      assert.equal(events.events.at(-1).name, 'persist');
      const history = (await readJson('/api/runs')).runs;
      const row = history.find(item => item.run_id === run.run_id);
      assert.equal(row?.status, run.status);
      assert.deepEqual(row.confirmation, stored.confirmation);
      await page.reload();
      await ready(page);
      assert.equal(await page.locator('#case-state b').textContent(), run.status);
      assert.equal(await page.locator('#history-select').inputValue(), run.run_id);
      await panel(page, '.trace-trigger', true);
      for (const [selector, suffix] of [['#export-json','json'], ['#export-report','html']]) {
        const downloading = page.waitForEvent('download');
        await page.locator(selector).click();
        const file = await downloading;
        assert.equal(file.suggestedFilename(), `egra-${run.run_id}.${suffix}`);
        const data = await fs.readFile(await file.path(), 'utf8');
        if (suffix === 'json') assert.deepEqual(JSON.parse(data), stored);
        else {
          const summary = data.split('<pre>')[0];
          assert.ok(summary.includes(run.run_id) && summary.includes(`<strong>${run.status}</strong>`));
          assert.equal(summary.includes('data:image/png;base64,'), Boolean(stored.analysis.facial.frame_url));
          assert.ok(summary.includes(review === 'confirm' ? '<dd>Confirmed' : '<dd>Rejected'));
          if (stored.review_required) assert.ok(summary.includes('Run review</dt><dd>Review required'));
          if ([2,3].includes(stored.evidence_contract?.schema_version) && stored.evidence_contract.reliability.risk === false)
            assert.ok(summary.includes('Evidence risk</dt><dd>No additional risk flag'));
        }
      }
      await panel(page, '.trace-trigger', false);
    }

    await page.goto(url);
    await ready(page);
    await page.evaluate(() => document.fonts.ready);
    const health = await readJson('/api/health');
    assert.equal(health.distribution, local ? 'local-cad' : 'public-synthetic');
    const modelState = await page.locator('#orthosis-canvas').getAttribute('data-model-state');
    assert.equal(modelState, hasModel ? 'ready' : 'unavailable');
    if (hasModel) assert.ok((await page.locator('#model-download').getAttribute('href')).endsWith(asset));
    else {
      assert.match(await page.locator('#model-fallback').textContent(), /optional.*model/i);
      assert.ok(await page.locator('#model-download').isHidden());
    }
    const normal = await run('A24');
    const bookmark = page.url();
    assert.deepEqual(normal.validation_steps.map(s => s.status), ['RECONCILE', 'VALID']);
    assert.equal(await page.locator('[data-event-semantic="trigger_phase"] span').innerText(), 'Not reported');
    assert.equal(await page.locator('.paths-row').count(), 3);
    const geometry = await page.evaluate(() => ({
      columns: getComputedStyle(document.querySelector('.trace-workbench')).gridTemplateColumns.split(' ').map(parseFloat),
      cards: [...document.querySelectorAll('.final-requirement')].map(card => {
        const b = card.getBoundingClientRect();
        return {bottom: Math.round(b.bottom), visible: b.top >= 0 && b.bottom <= innerHeight &&
          card.contains(document.elementFromPoint(b.x + b.width / 2, b.bottom - 2))};
      }),
      outcomes: [...document.querySelectorAll('.paths-outcome')].map(el => {
        const b = el.getBoundingClientRect(); return [b.width, b.height];
      }),
    }));
    const sum = geometry.columns.reduce((a,b) => a+b, 0);
    assert.deepEqual(geometry.columns.map(w => Math.round(100*w/sum)), [30,46,24]);
    assert.equal(geometry.cards.length, 3);
    assert.ok(geometry.cards.every(card => card.visible));
    assert.deepEqual(geometry.outcomes, [[90,30],[90,30],[90,30]]);
    await checkRiskAndReview(normal, 'supported', false, false);
    async function checkCad() {
      for (const [part, pin] of [['strap','01'],['cushion','02'],['liner',null]]) {
        await page.locator('[data-model-part="'+part+'"]').click();
        assert.equal(await page.locator('#orthosis-canvas').getAttribute('data-highlighted-part'), pin ? part : 'none');
        assert.equal(await page.locator('#model-pin').isVisible(), Boolean(pin));
        if (pin) assert.equal(await page.locator('#model-pin').textContent(), pin);
      }
      await page.locator('#model-spin').click();
      assert.equal(await page.locator('#model-spin').getAttribute('aria-pressed'), 'true');
      await page.locator('#model-reset').click();
      assert.equal(await page.locator('#model-spin').getAttribute('aria-pressed'), 'false');
      await page.locator('[data-model-part="strap"]').click();
      const host = page.locator('#orthosis-canvas');
      const pinPosition = () => page.locator('#model-pin').evaluate(node => node.style.transform);
      const home = await pinPosition();
      await host.press('ArrowRight');
      assert.notEqual(await pinPosition(), home);
      await host.press('0');
      const beforeDrag = await pinPosition();
      const bounds = await host.boundingBox();
      const x = bounds.x + bounds.width / 2, y = bounds.y + bounds.height / 2;
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + 32, y + 8, {steps:4});
      await page.mouse.up();
      assert.notEqual(await pinPosition(), beforeDrag);
      await page.locator('#model-reset').click();
    }
    if (hasModel) await checkCad();
    for (const name of ['profile','memory','boundary']) {
      await page.locator('[data-context="'+name+'"]').click();
      assert.ok(await page.locator('[data-context-panel="'+name+'"]').isVisible());
    }
    await page.waitForFunction(() => ['face-frame','movement-frame'].every(id => document.getElementById(id).naturalWidth > 0));
    if (hasModel) await page.locator('[data-model-part="cushion"]').click();
    await panel(page, '.trace-trigger', true);
    const reviewNotes = 'Checked against the synthetic evidence.';
    await page.locator('#confirmation-notes').fill(reviewNotes);
    await panel(page, '#session-switcher', true);
    await page.locator('#reload-history').click();
    await ready(page);
    assert.equal(await page.locator('#confirmation-notes').inputValue(), reviewNotes);
    if (hasModel) {
      assert.equal(await page.locator('#orthosis-canvas').getAttribute('data-highlighted-part'), 'cushion');
      assert.ok(await page.locator('.is-inspected[data-requirement="cushion"]').count());
    }
    await panel(page, '#session-switcher', false);
    await decision(page, '#confirm-run', 'confirm');
    if (hasModel) assert.equal(await page.locator('#orthosis-canvas').getAttribute('data-highlighted-part'), 'cushion');
    await page.getByText('Synthetic movement video', {exact:true}).click();
    await page.locator('#evidence-video').evaluate(async video => {
      video.muted = true;
      await video.play();
      video.pause();
      video.currentTime = 12;
    });
    await page.waitForFunction(() => {
      const video = document.querySelector('#evidence-video');
      return !video.seeking && Math.abs(video.currentTime - 12) < 0.2 && Math.abs(video.duration - 24) < 0.1;
    });
    await checkSavedCase(normal, 'confirm');
    const other = await context.newPage();
    await other.goto(bookmark);
    await ready(other);
    assert.equal(await other.locator('#case-state b').textContent(), 'VALID');
    await panel(page, '.trace-trigger', false);
    const missing = await run('FACE_MISSING');
    assert.equal(missing.formulation.route, 'matched');
    assert.equal(missing.formulation.source_run_id, normal.run_id);
    assert.equal(missing.review_required, true);
    assert.equal(await page.locator('#face-frame').isVisible(), false);
    await checkRiskAndReview(missing, 'undetermined', true, true);
    await decision(page, '#confirm-run', 'confirm');
    await checkSavedCase(missing, 'confirm');
    const locked = await run('LOCKED_LINER');
    assert.equal(locked.status, 'UNRESOLVED');
    await checkRiskAndReview(locked, 'supported', false, true);
    assert.equal(await page.locator('.final-requirement').count(), 0);
    assert.ok(await page.locator('#confirm-run').isDisabled());
    if (hasModel) assert.equal(await page.locator('#orthosis-canvas').getAttribute('data-highlighted-part'), 'none');
    assert.ok(await page.locator('#model-pin').isHidden());
    assert.ok(locked.handoff?.conflicts?.length);
    const denied = await context.request.post(url+'/api/runs/'+locked.run_id+'/confirm', {data:{decision:'confirm'}});
    assert.equal(denied.status(), 409);
    await decision(page, '#reject-run', 'reject');
    await checkSavedCase(locked, 'reject');

    await page.goto(bookmark);
    await ready(page);
    await decision(page, '#reject-run', 'reject');
    await panel(other, '#session-switcher', true);
    await other.locator('#reload-history').click();
    await other.waitForFunction(() => !window.LiveWorkflow.state.busy && window.LiveWorkflow.state.run.confirmation.decision === 'reject');
    assert.match(await other.locator('#confirmation-status').textContent(), /Rejected/);
    await other.route('**/api/**', route => route.abort());
    await other.locator('#reload-history').click();
    await other.waitForFunction(() => !window.LiveWorkflow.state.busy && !window.LiveWorkflow.state.connected);
    assert.equal(await other.locator('#case-state b').textContent(), 'OFFLINE');
    assert.ok(await other.locator('#confirm-run').isDisabled());
    await other.unroute('**/api/**');
    await other.locator('#reload-history').click();
    await ready(other);
    assert.equal(await other.locator('#case-state b').textContent(), 'VALID');
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({edition:health.distribution, cases:[normal.status,missing.status,locked.status],
      geometry, modelState, savedCases:3, downloads:6, history:'refreshed', offline:'reconnected', errors}));
  } finally {
    try { if (browser) await browser.close(); } finally {
      if (server.pid && server.exitCode === null && server.signalCode === null) {
        const closed = once(server, 'close'); server.kill(); await closed;
      }
      if (path.dirname(path.resolve(temporary)) !== path.resolve(os.tmpdir()) ||
          !path.basename(temporary).startsWith('egra-browser-')) throw Error('Unexpected temporary directory');
      await fs.rm(temporary, {recursive:true, force:true, maxRetries:5, retryDelay:150});
    }
  }
}

check(process.argv[2] || 'egra_demo').catch(error => { console.error(error); process.exitCode = 1; });
