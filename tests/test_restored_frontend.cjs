'use strict';
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const vm=require('node:vm');
const {adaptRun,specs}=require('../frontend/run-adapter.js');
const {deriveCheckRows,boundaryEdgePath}=require('../frontend/solver-visuals.js');
const {deriveViewModel,partPresentation}=require('../frontend/app.js');
const {createTransport}=require('../frontend/live-workflow.js');
const clone=value=>JSON.parse(JSON.stringify(value));
function fixture(){
  const ids=['H_DOMAIN','E_CONTACT','E_MIGRATION','E_ADJUSTABLE','D1_CONTACT_RELIEF','D2_CONTACT_AREA','D3_STABILIZATION','D4_RETENTION_COMPENSATION','H_FIXED_LINER','D5_NO_UNNEEDED_CHANGE'];
  return {status:'VALID',case_id:'A24',case:{case_id:'A24',source_kind:'synthetic',raw_text:'下楼梯时左膝压迫，绑带勒得太紧',side:'left',task:'stair descent',configuration:'C2',participant:{id:'SYN-A24',prior_migration:true},product:{liner_adjustable:true}},analysis:{boundary:{start:9.006,end:16.51},physiology:{severity:'moderate'},facial:{available:true,pspi:6.2},reliability:{consistency:'supported',risk:false},evidence:[{id:'TXT_FACTOR'},{id:'EMG_SEVERITY'}],semantics:{location:'medial knee contact',sensation:'pressure',activity:'stair descent'},chart:{times:[0,12,24],raw:[0,.2,0],rms:[.01,.12,.01]}},requirements:specs.map(spec=>({id:spec.backendId,module:spec.id,parameter:spec.key,direction:spec.direction.toLowerCase(),origin:spec.id==='liner'?'reconciled':'direct',status:'validated',rule_id:spec.rule,evidence_ids:['TXT_FACTOR','EMG_SEVERITY']})),constraints:ids.map(id=>({id,satisfied:true})),solver:{status:'sat',model:{strap_preload:-1,cushion_contact_area:1,liner_retention:1},message:'sat'},retrieval:{matches:[{case_id:'DECLARED',origin:'declared_demo_reference',score:1}]}};
}
// Execute the real workflow module with its actual injected fetch transport.
// setRun's renderer contract mirrors app.js: hydrate a run/empty model and write
// the result header. Its setPending implementation is extracted verbatim from
// app.js, so a workflow ordering mistake cannot be hidden by a forgiving stub.
async function lifecycleHarness(bookmark='') {
  const elements=new Map();
  function element(id){
    if(elements.has(id))return elements.get(id);
    const value={id,textContent:'',value:'',hidden:false,disabled:false,attributes:{},handlers:{},children:[],dataset:{},style:{},
      classList:{add(){},remove(){},contains(){return false;}},
      setAttribute(name,value){this.attributes[name]=value;},removeAttribute(name){delete this.attributes[name];},
      querySelector(){return element(`${id}-child`);},
      addEventListener(name,handler){this.handlers[name]=handler;},
      replaceChildren(...children){this.children=children;this.value=children[0]?.value || '';},
      append(child){if(this.children.length===0)this.value=child.value || '';this.children.push(child);},pause(){},load(){},click(){}};
    elements.set(id,value);return value;
  }
  let mode='success';const saved={...fixture(),run_id:'old-valid',created_at:'2026-10-07',stages:[]};
  const location={href:`http://localhost/${bookmark?'?run='+bookmark:''}`,search:bookmark?'?run='+bookmark:''};
  const context={URL,URLSearchParams,console,Promise,Option:function(text,value){this.text=text;this.value=value;},location,
    history:{replaceState(_a,_b,url){location.href=String(url);location.search=new URL(location.href).search;}},
    document:{getElementById:element,querySelectorAll(){return [];},querySelector(){return null;}},
    RunAdapter:{adaptRun},
    fetch:async(url,options={})=>{
      if(mode==='offline')throw new Error('API stopped');
      const failed=(mode==='history404' && url==='/api/runs/missing') || (mode==='run500' && url==='/api/runs' && options.method==='POST');
      return {ok:!failed,status:mode==='history404'?404:500,json:async()=>failed?{detail:'Lifecycle request failed'}:url==='/api/cases'?{cases:[saved.case]}:url==='/api/runs'?{runs:[saved]}:saved};
    }};
  context.window=context;vm.createContext(context);
  vm.runInContext("const page=document.getElementById('case-workbench'), trigger=document.getElementById('analysis-trigger'), triggerLabel=document.getElementById('trigger-label'), caseState=document.getElementById('case-state').querySelector('b'), analysisStatus=document.getElementById('analysis-status'); let running=false; function updatePhaseRail() {}",context);
  const source=fs.readFileSync(path.resolve(__dirname,'../frontend/app.js'),'utf8');
  const start=source.indexOf('  function setPending(pending, message) {');
  const end=source.indexOf('\n  }',start)+4;
  assert(start>=0 && end>start);
  vm.runInContext(source.slice(start,end),context);
  context.CaseAnalysis={setPending:vm.runInContext('setPending',context),setRun(run){element('case-state-child').textContent=run?(adaptRun(run).valid?'VALID':run.status):'READY';element('analysis-trigger').disabled=false;}};
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../frontend/live-workflow.js'),'utf8'),context);
  for(let count=0;count<10;count++)await new Promise(resolve=>setImmediate(resolve));
  return {context,element,saved,setMode(value){mode=value;},header(){return element('case-state-child').textContent;}};
}
async function checkLifecycle(){
  const offline=await lifecycleHarness();offline.context.LiveWorkflow.record(offline.saved);offline.setMode('offline');await offline.context.LiveWorkflow.initialize();
  const missing=await lifecycleHarness();missing.context.LiveWorkflow.record(missing.saved);missing.element('history-select').value='missing';missing.setMode('history404');await missing.element('history-select').handlers.change();
  const failed=await lifecycleHarness();failed.context.LiveWorkflow.record(failed.saved);failed.setMode('run500');await failed.element('analysis-trigger').handlers.click();
  const observed=[offline.header(),missing.header(),failed.header(),new URL(missing.context.location.href).searchParams.get('run'),new URL(failed.context.location.href).searchParams.get('run')];
  assert.deepEqual(observed,['OFFLINE','ERROR','ERROR',null,null],`terminal connection/error/URL states: ${JSON.stringify(observed)}`);
  assert.equal(offline.context.LiveWorkflow.state.run.run_id,'old-valid','offline refresh keeps the saved snapshot');
  for(const harness of [offline,missing,failed]){
    assert.equal(harness.context.LiveWorkflow.state.busy,false);assert.equal(harness.element('analysis-trigger').disabled,false);assert.equal(harness.element('case-select').disabled,false);assert.equal(harness.element('history-select').disabled,false);
    assert.match(harness.element('workflow-error').textContent,/API stopped|Lifecycle request failed/);
  }
  offline.setMode('success');await offline.context.LiveWorkflow.initialize();assert.equal(offline.header(),'VALID');assert.equal(offline.element('workflow-error').hidden,true);
  const unmatched=await lifecycleHarness();
  unmatched.saved.case.frame_path='A24/frame.png';
  unmatched.saved.analysis.facial.frame_url=null;
  unmatched.context.LiveWorkflow.record(unmatched.saved);
  assert.equal(unmatched.element('face-frame').hidden,true);
  assert.equal(unmatched.element('face-placeholder').textContent,'Representative frame unavailable');
  const bookmarked=await lifecycleHarness('old-valid');assert.equal(bookmarked.context.LiveWorkflow.state.run?.run_id,'old-valid');assert.equal(bookmarked.header(),'VALID');
}
async function main(){
  await checkLifecycle();
  const normal=fixture(), adapted=adaptRun(normal);
  assert.equal(adapted.valid,true);
  assert.equal(adapted.model.event.window,'9.0–16.5 s');
  assert.equal(adapted.model.event.location,'Left medial knee contact');
  const right=clone(normal);right.case.side='right';assert.equal(adaptRun(right).model.event.location,'Right medial knee contact');
  delete right.case.side;assert.equal(adaptRun(right).model.event.location,'medial knee contact');
  assert.deepEqual(adapted.data.series.time,[0,12,24]);
  assert.deepEqual(deriveCheckRows(adapted.model.candidates,adapted.model.constraintGates).map(row=>[row.grounding,row.outcome]),[['Initial Draft','Selected'],['Initial Draft','Selected'],['Reconciliation','Selected']]);
  assert.equal(deriveViewModel(adapted.model).requirements.length,3);
  assert.deepEqual(adapted.model.validatedRequirement.evidenceIds,['TXT_FACTOR','EMG_SEVERITY']);
  const two=clone(normal);
  two.case.participant.prior_migration=false;
  two.requirements.pop();
  two.solver.model.liner_retention=0;
  assert.equal(adaptRun(two).valid,true);
  assert.equal(deriveViewModel(adaptRun(two).model).requirements.length,2);
  const ready=adaptRun(null,normal.case);
  assert.equal(ready.valid,false);assert.equal(ready.model.candidates.length,0);assert.equal(ready.model.requirements.length,0);
  for(const mutate of [
    run=>run.status='UNRESOLVED',run=>run.status='RECOVER',run=>run.solver.status='unsat',run=>run.solver.model=null,
    run=>run.requirements[0].status='unresolved',run=>run.requirements[0].rule_id='WRONG',run=>run.requirements[1].direction='decrease',
    run=>run.analysis.evidence=[],run=>run.constraints.find(c=>c.id==='H_DOMAIN').satisfied=null,
    run=>run.constraints.find(c=>c.id==='D3_STABILIZATION').satisfied=false,
    run=>run.constraints=run.constraints.filter(c=>c.id!=='H_FIXED_LINER'),run=>run.requirements.pop()
  ]){
    const run=clone(normal);mutate(run);const mapped=adaptRun(run);
    assert.equal(mapped.valid,false);
    assert.equal(mapped.model.candidates.some(c=>c.outcome==='selected'),false);
    assert.equal(deriveCheckRows(mapped.model.candidates,mapped.model.constraintGates).some(row=>row.outcome==='Selected'),false);
    assert.equal(deriveViewModel(mapped.model).requirements.length,0);
    assert.equal(partPresentation('strap',mapped.valid).group,null);
  }
  const absent=clone(normal);absent.analysis.facial={available:false};absent.analysis.reliability={consistency:'undetermined',risk:true};
  assert.equal(adaptRun(absent).valid,true);assert.equal(adaptRun(absent).model.event.reliability[0].label,'Missing');assert.equal(adaptRun(absent).model.event.reliability[2].label,'Review required');
  const locked=clone(normal);locked.status='UNRESOLVED';locked.solver={status:'unsat',model:null};locked.case.product.liner_adjustable=false;
  const fixed=adaptRun(locked);assert.equal(fixed.valid,false);assert.equal(fixed.model.productGraph.nodes.find(n=>n.id==='liner').kind,'blocked');
  assert.equal(partPresentation('liner',true).group,null);assert.equal(partPresentation('liner',true).pin,null);
  const edge=adapted.model.productGraph.edges.find(e=>e.route==='compensation');
  const nodes=Object.fromEntries(adapted.model.productGraph.nodes.map(n=>[n.id,n]));
  assert.match(boundaryEdgePath(edge,nodes.preload,nodes.liner),/L 264 148$/);
  const connection=[];
  const request=createTransport(async()=>{throw new Error('offline');},value=>connection.push(value));
  await assert.rejects(request('/api/cases'),/Cannot connect/);
  const conflict=createTransport(async()=>({ok:false,status:409,json:async()=>({detail:'Invalid run cannot be confirmed'})}),value=>connection.push(value));
  await assert.rejects(conflict('/api/runs/x/confirm'),/Invalid run/);
  const recover=createTransport(async()=>({ok:true,json:async()=>({cases:[]})}),value=>connection.push(value));
  assert.deepEqual(await recover('/api/cases'),{cases:[]});assert.deepEqual(connection,[false,true,true]);
  const html=fs.readFileSync(path.resolve(__dirname,'../frontend/index.html'),'utf8');
  assert.doesNotMatch(html,/src="assets\/frames\//);assert.doesNotMatch(html,/src="assets\/data\//);
  if(process.argv.includes('--api')){
    const base=new URL(process.env.EGRA_API_URL || 'http://127.0.0.1:8766').origin;
    for(const [id,valid] of [['A24',true],['FACE_MISSING',true],['LOCKED_LINER',false]]) {
      const response=await fetch(`${base}/api/runs`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({case_id:id})});
      assert.equal(response.ok,true);const run=await response.json(),mapped=adaptRun(run);assert.equal(mapped.valid,valid,id);
      assert.equal(deriveViewModel(mapped.model).requirements.length,valid?3:0);
      assert.equal(run.case.source_kind,'synthetic');
      if(id==='FACE_MISSING')assert.equal(mapped.model.event.reliability[0].label,'Missing');
      if(id==='LOCKED_LINER')assert.equal(mapped.model.candidates.some(c=>c.outcome==='selected'),false);
      const reload=await (await fetch(`${base}/api/runs/${run.run_id}`)).json();assert.equal(adaptRun(reload).valid,valid);
    }
  }
  console.log('Restored frontend adapter, failed gates, geometry, asset references, and transport checks passed'+(process.argv.includes('--api')?' with three persisted live API scenarios.':'.'));
}
main().catch(error=>{console.error(error);process.exitCode=1;});
