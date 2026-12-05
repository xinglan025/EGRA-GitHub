'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { existsSync } = require('node:fs');
const path = require('node:path');
const { adaptRun, derivePhaseRail } = require('../frontend/run-adapter.js');
const { deriveViewModel, partPresentation } = require('../frontend/app.js');
const { createTransport } = require('../frontend/live-workflow.js');
const savedRun = require('./fixtures/valid-run.cjs')();
const {deriveCheckRows}=require('../frontend/solver-visuals.js');

test('a validated cushion-only draft displays the selected design goal and its own evidence', () => {
  const run=structuredClone(savedRun);
  run.workflow_version=5;
  run.confirmable=true;
  run.requirements=run.requirements.filter(row=>row.module==='cushion');
  run.solver.model.strap_preload=0;
  run.solver.model.liner_retention=0;
  const view=deriveViewModel(adaptRun(run).model);
  assert.deepEqual(view.requirements.map(row=>row.number),['02']);
  assert.deepEqual(view.requirement.path,['Medial cushion pad','Contact area','Increase']);
  assert.equal(partPresentation('strap', true, ['cushion']).pin, null);
  assert.equal(partPresentation('cushion', true, ['cushion']).pin, '02');
  delete run.confirmable;
  run.drafts=[{kind:'initial',version:1,requirements:structuredClone(run.requirements)}];
  run.validation_steps=[{status:'VALID',solver_status:'sat',draft_version:1}];
  assert.equal(adaptRun(run).valid,true);
  run.drafts[0].requirements[0].direction='decrease';
  assert.equal(adaptRun(run).valid,false);
});

test('the draft that introduced the current action is independent of its evidence origin', () => {
  const run=structuredClone(savedRun);
  const [strap,cushion,liner]=run.requirements;
  for(const item of run.requirements)item.reconciliation_basis={source_draft_version:1,change:item===cushion?'preserved':'added'};
  run.drafts=[{version:1,kind:'initial',requirements:[{...cushion,reconciliation_basis:undefined}]},
             {version:2,kind:'reconciled',requirements:run.requirements}];
  const model=adaptRun(run).model;
  const rows=deriveCheckRows(model.candidates,model.constraintGates);
  assert.deepEqual(rows.map(row=>row.grounding),['Reconciliation','Initial Draft','Reconciliation']);
  assert.match(model.requirements[0].provenance,/Reconciliation v2 · added.*Evidence origin: direct/);
  assert.match(model.requirements[1].provenance,/Initial Draft v1.*preserved in v2/);
  assert.equal(model.productGraph.nodes.find(node=>node.id==='preload').provenance,model.requirements[0].provenance);
  assert.equal(model.productGraph.edges.find(edge=>edge.target==='preload').pathType,'reconciled');
  assert.equal(model.productGraph.edges.find(edge=>edge.source==='compression' && edge.target==='strap').pathType,'direct');
  assert.equal(strap.origin,'direct'); assert.equal(liner.origin,'reconciled');
  run.drafts[0].requirements.push({...strap,direction:'increase'});
  strap.reconciliation_basis.change='revised';
  assert.match(adaptRun(run).model.requirements[0].provenance,/Reconciliation v2 · revised/);
  delete run.drafts;
  const legacy=adaptRun(run).model;
  assert.equal(legacy.valid,true);
  assert.ok(deriveCheckRows(legacy.candidates,legacy.constraintGates).every(row=>row.grounding==='Not recorded' && row.outcome==='Selected'));
});

test('Trigger phase uses the recorded phase and keeps an unspecified phase separate from the task', () => {
  const run = structuredClone(savedRun);
  run.analysis.semantics.activity = 'stair descent';
  run.analysis.semantics.trigger_phase = 'weight bearing';
  const displayed = () => deriveViewModel(adaptRun(run).model).event.semantics.find(item => item.id === 'trigger_phase')?.label;
  assert.equal(displayed(), 'Weight bearing');
  run.analysis.semantics.trigger_phase = null;
  assert.equal(displayed(), 'Not reported');
  delete run.analysis.semantics.trigger_phase;
  assert.equal(displayed(), 'Not reported');
});

test('Returned component installation and adjustment limits control the graph, candidate gates and CAD eligibility', () => {
  const run = structuredClone(savedRun);
  run.case.product.liner_adjustable = true;
  run.context = { product_boundary: { modules: {
    strap: { installed: true, adjustable: false }, cushion: { installed: true, adjustable: true },
    liner: { installed: false, adjustable: false }, hinge: { installed: false, adjustable: false },
  } } };
  const { model, valid } = adaptRun(run);
  assert.equal(model.contextModules.find(item => item.id === 'boundary').status, 'Liner absent');
  const blocked = model.productGraph.nodes.filter(node => node.kind === 'blocked').map(node => node.id);
  assert.deepEqual(blocked.sort(), ['hinge','liner','preload','retention','strap']);
  assert.equal(model.candidates.find(row => row.id === 'strap').gates.boundary, 'blocked');
  assert.equal(valid, false);
  assert.equal(partPresentation('strap', valid).pin, null);
});

test('A stored VALID label cannot validate a missing solver model or a failed final validation stage', () => {
  for (const mutate of [run => { run.solver.model = null; }, run => {
    run.stages.push({ name: 'validate', status: 'warning' });
  }]) {
    const run = structuredClone(savedRun);
    mutate(run);
    const { model, valid } = adaptRun(run);
    assert.equal(model.actualStatus, 'UNVERIFIED');
    assert.equal(model.validatedRequirement.trace, 'UNVERIFIED');
    assert.equal(valid, false);
    assert.deepEqual(deriveViewModel(model).requirements, []);
  }
  assert.equal(adaptRun(savedRun).model.actualStatus, 'VALID');
});

test('Phase progress follows the last stored outcome of each phase and stops at a skipped or failed phase', () => {
  const completed = ['localize','ground','formulate','validate'].map(name => ({ name, status: 'completed' }));
  assert.equal(derivePhaseRail(completed).progress, 100);
  const result = derivePhaseRail([...completed, { name: 'validate', status: 'warning' }]);
  assert.equal(result.stages[3].status, 'warning');
  assert.ok(Math.abs(result.progress - 200 / 3) < 1e-8);
  assert.equal(derivePhaseRail([{ name: 'localize', status: 'error' }]).progress, 0);
});

test('Unverified view models cannot expose cards, and a component omitted from a valid run has no adjustment', () => {
  const { model } = adaptRun(savedRun);
  model.valid = false;
  const view = deriveViewModel(model);
  assert.equal(view.requirementState, 'No valid requirement');
  assert.deepEqual(view.requirements, []);
  assert.equal(partPresentation('liner', true, ['strap', 'cushion']).status, 'No validated adjustment for this component');
  assert.equal(partPresentation('liner', true, ['strap', 'cushion','liner']).status, '03 Anti-slip liner · No mapped mesh');
});

test('Older partial records with missing or malformed collections remain readable without certifying them', () => {
  const run = structuredClone(savedRun);
  run.requirements = {};
  run.constraints = null;
  run.analysis.evidence = {};
  const { model, valid } = adaptRun(run);
  assert.equal(model.actualStatus, 'UNVERIFIED');
  assert.equal(valid, false);
  assert.deepEqual(model.requirements, []);
});

test('A required run review and skipped retrieval retain their recorded statuses', () => {
  const run = structuredClone(savedRun);
  run.status = 'RECOVER';
  run.review_required = true;
  run.analysis.reliability.risk = false;
  run.retrieval = {};
  run.stages.push({name: 'retrieve', status: 'skipped'});
  const { model } = adaptRun(run);
  assert.equal(model.event.reliability.find(item => item.id === 'risk').label, 'Run review required');
  assert.equal(model.contextModules.find(item => item.id === 'memory').status, 'Skipped');
});

test('A qualified event may require review while its Equation 9 risk flag is clear', () => {
  const run = structuredClone(savedRun);
  run.review_required = true;
  run.analysis.reliability.risk = true;
  for (const [workflow, schema] of [[4,2], [5,3]]) {
    run.workflow_version = workflow;
    run.evidence_contract = {schema_version:schema,reliability:{risk:false,review_required:true}};
    assert.equal(adaptRun(run).model.event.reliability.find(item => item.id === 'risk').label, 'Not flagged');
    run.evidence_contract = null;
    assert.equal(adaptRun(run).model.event.reliability.find(item => item.id === 'risk').label, 'Not assessed');
  }
});

test('A conflicting reported side stays attached to the evidence and unavailable PSPI has no numeric value', () => {
  const run = structuredClone(savedRun);
  run.status = 'RECOVER';
  run.analysis.semantics.reported_side = 'right';
  run.analysis.facial.pspi = null;
  const { model } = adaptRun(run);
  assert.equal(model.event.location, 'Right medial knee contact');
  assert.equal(model.event.reliability[0].label, 'Available · PSPI unavailable');
});

test('An archived record missing case metadata never borrows the selected case statement or participant', () => {
  const run = {status:'RECOVER', case_id:'ARCHIVED', case:null};
  const { model } = adaptRun(run, savedRun.case);
  assert.equal(model.session.id, 'ARCHIVED');
  assert.equal(model.event.summary, 'Raw text unavailable');
  assert.equal(model.contextModules[0].status, 'Not loaded');
});

test('An authoritative API verdict does not rerun the historical rule-name policy while CAD still requires a matching assignment', async () => {
  const snapshot=structuredClone(savedRun);
  snapshot.constraints.find(rule=>rule.id==='D3_STABILIZATION').id='STABILITY_POLICY_V2';
  assert.equal(adaptRun(snapshot).valid,false,'an unverified offline schema stays neutral');
  const request=createTransport(async()=>new Response(JSON.stringify(snapshot), {headers:{'X-EGRA-Confirmable':'true'}}),()=>{});
  const certified=await request('/api/runs/example');
  assert.equal(adaptRun(certified).valid,true);
  certified.solver.model.strap_preload=1;
  assert.equal(adaptRun(certified).valid,false,'the visible decrease cannot be attached to an increase');
});

test('Offline snapshots require a completed validation stage and an unambiguous saved constraint trace', () => {
  const run=structuredClone(savedRun);
  run.stages=[];
  assert.equal(adaptRun(run).valid,false);
  run.stages=savedRun.stages;
  run.constraints.push(run.constraints[0]);
  assert.equal(adaptRun(run).valid,false);
});

test('Only terminal backend statuses can be displayed for a historical result', () => {
  for (const status of [undefined, null, 'READY', 'RECONCILE', 'unexpected']) {
    assert.equal(adaptRun({...savedRun,status}).model.actualStatus,'UNVERIFIED');
  }
  assert.equal(adaptRun({...savedRun,status:'NO_DISCOMFORT'}).model.actualStatus,'NO_DISCOMFORT');
});

test('The API, review control and visible status agree for the same intact and damaged snapshots', async () => {
  const project = path.resolve(__dirname, '..');
  const interpreter = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python';
  const localPython = path.join(project, '.venv', interpreter);
  const python = process.env.EGRA_TEST_PYTHON || (existsSync(localPython) ? localPython : 'python');
  const script = `
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from fastapi.testclient import TestClient
from egra_core.main import create_app

with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp) / "datasets", Path(tmp) / "runs.sqlite3")) as api:
    original = api.post("/api/runs", json={"case_id": "A24"}).json()
    results = []
    for variant in ("intact", "source", "model", "evidence", "last_stage"):
        run = deepcopy(original)
        run["run_id"] = str(uuid4())
        if variant == "source":
            run["source_kind"] = "unspecified"
        elif variant == "model":
            run["solver"]["model"] = None
        elif variant == "evidence":
            run["requirements"][0]["evidence_ids"] = [run["analysis"]["evidence"][0]["id"]]
        elif variant == "last_stage":
            run["stages"].append({"name": "validate", "status": "warning"})
        api.app.state.storage.save_run(run)
        url = "/api/runs/" + run["run_id"]
        loaded = api.get(url)
        accepted = api.post(url + "/confirm", json={"decision": "confirm"}).status_code == 200
        results.append([variant, loaded.headers.get("X-EGRA-Confirmable"), loaded.json(), accepted])
    print(json.dumps(results, ensure_ascii=True))
`;
  const output = execFileSync(python, ['-c', script], {
    cwd: project, env: { ...process.env, EGRA_AGENT_MODE: 'offline', PYTHONPATH: path.join(project, 'backend') },
    encoding: 'utf8', maxBuffer: 8 * 1024 * 1024,
  });
  for (const [variant, header, payload, accepted] of JSON.parse(output)) {
    assert.equal(accepted, variant === 'intact', variant);
    assert.equal(header, String(accepted), variant);
    const request = createTransport(async () => new Response(JSON.stringify(payload), {
      headers: { 'X-EGRA-Confirmable': header },
    }), () => {});
    const run = await request('/api/runs/' + payload.run_id);
    assert.equal(run.confirmable, accepted, variant);
    assert.deepEqual(JSON.parse(JSON.stringify(run)), payload);
    const { valid, model } = adaptRun(run);
    assert.equal(valid, accepted, variant);
    assert.equal(model.actualStatus, accepted ? 'VALID' : 'UNVERIFIED', variant);
    assert.equal(deriveViewModel(model).requirements.length, accepted ? 3 : 0, variant);
  }
});
