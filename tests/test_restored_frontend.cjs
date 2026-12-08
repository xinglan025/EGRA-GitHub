'use strict';
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const {createHash}=require('node:crypto');
const vm=require('node:vm');
const {adaptRun}=require('../frontend/run-adapter.js');
const fixture=require('./fixtures/valid-run.cjs');
const {deriveCheckRows,boundaryEdgePath}=require('../frontend/solver-visuals.js');
const {deriveViewModel,partPresentation}=require('../frontend/app.js');
const {createTransport}=require('../frontend/live-workflow.js');
const clone=value=>JSON.parse(JSON.stringify(value));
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
  let mode='success', adaptations=0;
  const saved={...fixture(),run_id:'old-valid',created_at:'2026-10-07'};
  const location={origin:'http://localhost',href:`http://localhost/${bookmark?'?run='+bookmark:''}`,search:bookmark?'?run='+bookmark:''};
  const context={URL,URLSearchParams,console,Promise,Option:function(text,value){this.text=text;this.value=value;},location,
    history:{replaceState(_a,_b,url){location.href=String(url);location.search=new URL(location.href).search;}},
    document:{getElementById:element,querySelectorAll(){return [];},querySelector(){return null;},
      createElement(name){return {tagName:name,textContent:''};}},
    RunAdapter:{adaptRun(...args){adaptations++;return adaptRun(...args);}},
    fetch:async(url,options={})=>{
      if(mode==='offline')throw new Error('API stopped');
      const failed=(mode==='history404' && url.startsWith('/api/runs/')) || (mode==='run500' && url==='/api/runs' && options.method==='POST') || (mode==='history500' && url==='/api/runs');
      const latest = {...saved,confirmation:{decision:'reject',notes:'Reviewed in another tab'}};
      return {ok:!failed,status:mode==='history404'?404:500,json:async()=>failed?{detail:'Lifecycle request failed'}:url==='/api/cases'?{cases:[saved.case]}:url==='/api/runs'?{runs:[saved]}:latest};
    }};
  context.window=context;vm.createContext(context);
  vm.runInContext("const page=document.getElementById('case-workbench'), trigger=document.getElementById('analysis-trigger'), triggerLabel=document.getElementById('trigger-label'), caseState=document.getElementById('case-state').querySelector('b'), analysisStatus=document.getElementById('analysis-status'); let running=false; function updatePhaseRail() {}",context);
  const source=fs.readFileSync(path.resolve(__dirname,'../frontend/app.js'),'utf8');
  const start=source.indexOf('  function setPending(pending, message) {');
  const end=source.indexOf('\n  }',start)+4;
  assert(start>=0 && end>start);
  vm.runInContext(source.slice(start,end),context);
  context.CaseAnalysis={setPending:vm.runInContext('setPending',context),setRun(run,selectedCase){
    const adapted=context.RunAdapter.adaptRun(run,selectedCase);
    element('case-state-child').textContent=adapted.model.actualStatus;
    element('analysis-trigger').disabled=false;
    return adapted;
  }};
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../frontend/live-workflow.js'),'utf8'),context);
  for(let count=0;count<10;count++)await new Promise(resolve=>setImmediate(resolve));
  return {context,element,saved,setMode(value){mode=value;},header(){return element('case-state-child').textContent;},adaptations(){return adaptations;}};
}
async function checkLifecycle(){
  const archived=await lifecycleHarness();
  const auditRun={...archived.saved,
    execution:{provider:'codex-cli',model:'configured-model',llm_calls:1,skill_calls:[
      {number:1,skill:'formulation',outcome:'accepted',receipt:{response_model:'reported-model'}}]},
    evidence_contract:{fields:{sensation:{value:'pressure',evidence_ids:['T1']},
      trigger_phase:{value:null,evidence_ids:[]}},context:{activity:{value:'walk',evidence_ids:['T2','W']}},
      observations:{T1:{modality:'text',quote:'压迫',start:3,end:5},
        T2:{modality:'text',quote:'走路',start:0,end:2},W:{modality:'physiology',start_s:2,end_s:3}}},
    requirements:[{id:'R1',parameter:'strap_preload',direction:'decrease',reason:'The local pressure supports relief.',
      evidence_ids:['T1']}]};
  archived.context.LiveWorkflow.record(auditRun);
  assert.match(archived.element('analysis-mode').textContent,/configured-model · 1 model call$/);
  assert.match(archived.element('agent-brief').children.map(c=>c.textContent).join(' '),/formulation.*accepted.*reported-model/i);
  assert.match(archived.element('evidence-brief').children.map(c=>c.textContent).join(' '),/T1.*压迫.*3.*5/);
  assert.match(archived.element('evidence-brief').children.map(c=>c.textContent).join(' '),/Trigger phase.*Not reported/i);
  assert.match(archived.element('evidence-brief').children.map(c=>c.textContent).join(' '),/Activity.*T2.*走路.*W.*2–3 s/i);
  assert.match(archived.element('requirement-brief').children.map(c=>c.textContent).join(' '),/strap_preload.*decrease.*local pressure.*T1/);
  archived.context.LiveWorkflow.record({...archived.saved,execution:{provider:'offline',llm_calls:0,skill_calls:[]}});
  assert.match(archived.element('agent-brief').children.map(c=>c.textContent).join(' '),/0 model calls/);
  assert.equal(archived.element('analysis-mode').textContent,'offline rule analysis');
  const before=archived.adaptations();
  archived.context.LiveWorkflow.record({...archived.saved,confirmation:'confirm'});
  assert.equal(archived.adaptations()-before,1,'each snapshot is adapted once for the entire view');
  assert.match(archived.element('confirmation-status').textContent,/^Confirmed/);
  archived.context.LiveWorkflow.record({...archived.saved,stages:{},confirmation:'reject'});
  assert.match(archived.element('confirmation-status').textContent,/^Rejected/);
  assert.equal(archived.header(),'UNVERIFIED');
  assert.equal(archived.element('confirm-run').disabled,true);
  assert.equal(archived.element('stage-list').children.length,0);
  for (const [savedDecision, label] of [['confirmed','Confirmed'],['rejected','Rejected']]) {
    archived.saved.confirmation=savedDecision;
    archived.context.LiveWorkflow.record(archived.saved);
    assert.match(archived.element('confirmation-status').textContent,new RegExp('^'+label));
    await archived.context.LiveWorkflow.initialize();
    assert.ok(archived.element('history-select').children[1].text.endsWith(label));
  }
  archived.context.LiveWorkflow.record(archived.saved);
  archived.element('confirmation-notes').value='Unsaved reviewer note';
  await archived.context.LiveWorkflow.initialize();
  assert.equal(archived.element('confirmation-notes').value,'Unsaved reviewer note');
  assert.match(archived.element('confirmation-status').textContent,/Reviewed in another tab/);
  archived.element('history-select').value='';
  await archived.element('history-select').handlers.change();
  assert.equal(archived.context.LiveWorkflow.state.run,null);
  assert.equal(archived.element('confirmation-notes').value,'');
  archived.context.LiveWorkflow.record(archived.saved);
  archived.setMode('history404');
  await archived.element('confirm-run').handlers.click();
  assert.equal(archived.context.LiveWorkflow.state.run,null,'absent review target is cleared');
  assert.equal(archived.element('confirm-run').disabled,true);
  const offline=await lifecycleHarness();offline.context.LiveWorkflow.record(offline.saved);offline.setMode('offline');await offline.context.LiveWorkflow.initialize();
  const missing=await lifecycleHarness();missing.context.LiveWorkflow.record(missing.saved);missing.element('history-select').value='missing';missing.setMode('history404');await missing.element('history-select').handlers.change();
  const failed=await lifecycleHarness();failed.context.LiveWorkflow.record(failed.saved);failed.setMode('run500');await failed.element('analysis-trigger').handlers.click();
  const observed=[offline.header(),missing.header(),failed.header(),new URL(missing.context.location.href).searchParams.get('run'),new URL(failed.context.location.href).searchParams.get('run')];
  assert.deepEqual(observed,['OFFLINE','ERROR','ERROR',null,null],`terminal connection/error/URL states: ${JSON.stringify(observed)}`);
  assert.equal(offline.context.LiveWorkflow.state.run.run_id,'old-valid','offline refresh keeps the saved snapshot');
  assert.equal(offline.element('confirm-run').disabled,true);
  assert.match(offline.element('confirmation-status').textContent,/cached/i);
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
  const refreshed=await lifecycleHarness();refreshed.context.LiveWorkflow.record(refreshed.saved);
  refreshed.setMode('history500');await refreshed.context.LiveWorkflow.initialize();
  assert.equal(refreshed.context.LiveWorkflow.state.run.confirmation?.decision,'reject','partial refresh reloads the active record');
  assert.match(refreshed.element('confirmation-status').textContent,/Rejected/);
  assert.equal(refreshed.header(),'ERROR','the history request still failed');
  await refreshed.context.LiveWorkflow.initialize();assert.equal(refreshed.header(),'ERROR');
  refreshed.setMode('success');await refreshed.context.LiveWorkflow.initialize();assert.equal(refreshed.header(),'VALID');
  refreshed.setMode('history404');await refreshed.context.LiveWorkflow.initialize();
  assert.equal(refreshed.context.LiveWorkflow.state.run,null,'removed active record is cleared during refresh');
  assert.equal(new URL(refreshed.context.location.href).searchParams.get('run'),null);

  const media=await lifecycleHarness();const run=media.saved;
  Object.assign(run.case,{movement_frame_path:'A24/movement-03.png',video_path:'A24/video.mp4',frame_path:'A24/frame.png'});
  run.analysis.facial.frame_url='/datasets/A24/frame.png';
  media.context.LiveWorkflow.record(run);
  assert.equal(media.element('face-frame').hidden,true,'old runs without digests stay neutral');
  assert.equal(media.element('movement-frame').hidden,true);
  assert.equal(media.element('evidence-video').src,undefined);
  run.case.media_sha256=Object.fromEntries([run.case.frame_path,run.case.movement_frame_path,run.case.video_path].map(p=>[p,'a'.repeat(64)]));
  media.context.LiveWorkflow.record(run);
  assert.match(media.element('face-frame').src,/\/api\/runs\/old-valid\/media\/face$/);
  assert.match(media.element('movement-frame').src,/\/api\/runs\/old-valid\/media\/movement$/);
  assert.match(media.element('evidence-video').src,/\/api\/runs\/old-valid\/media\/video$/);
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
  assert.deepEqual(deriveCheckRows(adapted.model.candidates,adapted.model.constraintGates).map(row=>[row.grounding,row.outcome]),Array(3).fill(['Not recorded','Selected']));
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
  const badBody=createTransport(async()=>({ok:false,status:503,json:async()=>{throw new Error('not JSON');}}),()=>{});
  await assert.rejects(badBody('/api/cases'),error=>error.status===503 && /HTTP 503/.test(error.message));
  const recover=createTransport(async()=>({ok:true,json:async()=>({cases:[]})}),value=>connection.push(value));
  assert.deepEqual(await recover('/api/cases'),{cases:[]});assert.deepEqual(connection,[false,true,true]);
  const preservedStyles={
    'styles.css':'6996cef0f019550494ca503decd7de166cc1abb9b4585024210148cd60d796c4',
    'requirement-3d.css':'0ad76be2c11d6467bf9e53aa05a3368dcaa580460d185737b4ce5b2d3f3c4ae8',
    'paths.css':'0b892435b0b9968cfa941c57d2940083a3fc54b931330c457a5d072fb89045d1',
    'consistency.css':'a53f808d0932c9a15b1e58f8b4d61d968d65510c5157807a22ffc57c688fffb3',
    'content-update.css':'382c951c31becdd257c39d1f02a69cefd96b57f7f46ad4db907a5598c6065ba0'
  };
  for(const [name,digest] of Object.entries(preservedStyles)){
    const bytes=fs.readFileSync(path.resolve(__dirname,'../frontend',name));
    assert.equal(createHash('sha256').update(bytes).digest('hex'),digest,`${name} matches the preserved original`);
  }
  const html=fs.readFileSync(path.resolve(__dirname,'../frontend/index.html'),'utf8');
  assert.doesNotMatch(html,/src="assets\/frames\//);assert.doesNotMatch(html,/src="assets\/data\//);
  if(process.argv.includes('--api')){
    assert.ok(process.env.EGRA_API_URL, 'Set EGRA_API_URL to an isolated test server when using --api');
    const base=new URL(process.env.EGRA_API_URL).origin;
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
  console.log('Restored frontend adapter, failed gates, geometry, source CSS/media, and transport checks passed'+(process.argv.includes('--api')?' with three persisted live API scenarios.':'.'));
}
main().catch(error=>{console.error(error);process.exitCode=1;});
