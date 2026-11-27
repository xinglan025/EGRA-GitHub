(function (global) {
  'use strict';
  // HTTP responses, including 409, establish transport connectivity. Network
  // exceptions establish disconnection. Dependency injection supports regression checks.
  function createTransport(fetcher,onConnection) {
    return async function request(path,options={}) {
      let response;
      try {
        response=await fetcher(path,{...options,headers:{Accept:'application/json',...(options.body?{'Content-Type':'application/json'}:{}),...options.headers}});
      } catch(error) {
        onConnection(false,error);
        throw new Error(`Cannot connect to local API: ${error.message}`);
      }
      onConnection(true);
      const payload=await response.json();
      if (!response.ok) throw new Error(typeof payload.detail==='string'?payload.detail:`HTTP ${response.status}`);
      return payload;
    };
  }
  if (typeof module!=='undefined' && module.exports) module.exports={createTransport};
  if (typeof document==='undefined') return;
  const $=id=>document.getElementById(id);
  const state={cases:[],run:null,busy:false,connected:false,error:null};
  // This layer owns transport/request status after the presentation renderer has
  // hydrated a result. A saved VALID snapshot cannot overwrite OFFLINE or ERROR.
  function renderRequestStatus() {
    $('case-state').querySelector('b').textContent=!state.connected?'OFFLINE':state.busy?'PENDING':state.error?'ERROR':state.run?global.RunAdapter.adaptRun(state.run).valid?'VALID':state.run.status:'READY';
    $('case-state').title=state.connected?'Local API connected':'Local API disconnected';
    if(!state.busy && state.error)$('analysis-status').textContent=state.error;
  }
  const api=createTransport(global.fetch.bind(global),(connected)=>{
    state.connected=connected;
    $('api-status').textContent=connected?'Local API connected':'Local API offline · Refresh to reconnect';
    renderRequestStatus();
  });
  function errorMessage(error) {
    state.error=error.message;
    $('workflow-error').hidden=false; $('workflow-error').textContent=error.message;
    $('session-details').hidden=false; $('session-switcher').setAttribute('aria-expanded','true');
    $('analysis-status').textContent=error.message;
    renderRequestStatus();
  }
  function clearError() {state.error=null;$('workflow-error').hidden=true; $('workflow-error').textContent='';}
  function selectedCase() {return state.cases.find(item=>item.case_id===$('case-select').value);}
  function datasetUrl(path) {
    if (!path || typeof path!=='string') return null;
    const value=path.startsWith('/datasets/')?path:`/datasets/${path}`;
    const url=new URL(value,global.location.href);
    return url.origin===global.location.origin && url.pathname.startsWith('/datasets/')?url.href:null;
  }
  function assignImage(image,path,placeholder,message) {
    const url=datasetUrl(path);
    image.hidden=!url; if(placeholder) {placeholder.hidden=Boolean(url);if(message)placeholder.textContent=message;}
    image.onerror=()=>{image.hidden=true;image.removeAttribute('src');if(placeholder){placeholder.hidden=false;placeholder.textContent='Schematic unavailable';}};
    if(url) image.src=url; else image.removeAttribute('src');
  }
  function media(entry,analysis) {
    assignImage($('movement-frame'),entry?.movement_frame_path,$('movement-placeholder'),'Synthetic movement unavailable');
    document.querySelectorAll('.frame-strip figure').forEach((figure,index)=>{
      const frame=entry?.movement_frames?.[index];
      const image=figure.querySelector('img');
      image.alt=frame?`Synthetic stair descent schematic at ${frame.time_s} s`:`Synthetic movement frame ${index+1} unavailable`;
      assignImage(image,frame?.path,figure.querySelector('.synthetic-placeholder'),`Frame ${index+1} unavailable`);
    });
    const facial=analysis?.facial;
    const faceFrame = facial?.available
      ? Object.hasOwn(facial, 'frame_url') ? facial.frame_url : entry?.frame_path
      : null;
    const faceMessage = facial?.available ? 'Representative frame unavailable' : facial ? 'Face missing' : 'Not loaded';
    assignImage($('face-frame'),faceFrame,$('face-placeholder'),faceMessage);
    const video=$('evidence-video');video.pause();
    const url=datasetUrl(entry?.video_path);
    if(url)video.src=url;else video.removeAttribute('src');
    video.load();
  }
  function decisionState() {
    const valid=state.run && global.RunAdapter.adaptRun(state.run).valid;
    $('confirm-run').disabled=state.busy || !valid;
    $('reject-run').disabled=state.busy || !state.run;
    $('confirmation-notes').disabled=state.busy || !state.run;
    $('confirmation-status').textContent=state.run?.confirmation?`${state.run.confirmation.decision==='confirm'?'Confirmed':'Rejected'} · ${state.run.confirmation.notes || 'Saved decision'}`:state.run?valid?'Awaiting explicit review':'Confirmation disabled · no valid requirement':'No review decision';
  }
  function pending(value,message) {
    state.busy=value;
    $('case-select').disabled=value; $('history-select').disabled=value; $('reload-history').disabled=value;
    global.CaseAnalysis.setPending(value,message); decisionState();
    renderRequestStatus();
  }
  function record(run) {
    state.run=run;
    const url=new URL(global.location.href);
    if(run)url.searchParams.set('run',run.run_id);else url.searchParams.delete('run');
    global.history.replaceState({},'',url);
    global.CaseAnalysis.setRun(run,selectedCase());
    if(run) $('case-select').value=run.case_id;
    const entry=run?.case || selectedCase();
    media(entry,run?.analysis);
    $('run-summary').textContent=run?`${run.case_id} · ${run.status} · ${run.created_at}\n${run.run_id}`:'No saved run';
    $('confirmation-notes').value=run?.confirmation?.notes || '';
    $('stage-list').replaceChildren();
    (run?.stages || []).forEach(stage=>{
      const item=document.createElement('li');item.textContent=`${stage.name} · ${stage.status} · ${stage.elapsed_ms} ms — ${stage.message}`;$('stage-list').append(item);
    });
    $('requirement-record').textContent=run?JSON.stringify({requirements:run.requirements,constraints:run.constraints,solver:run.solver,validation_steps:run.validation_steps,drafts:run.drafts,reconciliation:run.reconciliation,handoff:run.handoff,display_boundary:'Hinge ROM fixed is a declared background presentation rule, not a Z3 hinge validation.'},null,2):'No run';
    $('evidence-record').textContent=run?JSON.stringify({raw_text:entry.raw_text,semantics:run.analysis?.semantics,boundary:run.analysis?.boundary,physiology:run.analysis?.physiology,facial:run.analysis?.facial,reliability:run.analysis?.reliability,event_package:run.event_package,source_kind:run.source_kind},null,2):'No run';
    $('run-record').textContent=run?JSON.stringify(run,null,2):'No run';
    for(const [id,suffix] of [['export-json','export'],['export-report','report']]) {
      if(run)$(id).href=`/api/runs/${encodeURIComponent(run.run_id)}/${suffix}`;else $(id).removeAttribute('href');
      $(id).setAttribute('aria-disabled',String(!run));
    }
    decisionState();
    if(run) {
      document.querySelector('[data-model-part="strap"]')?.click();
    }
    renderRequestStatus();
  }
  async function history(selected=state.run?.run_id) {
    const payload=await api('/api/runs');const select=$('history-select');
    select.replaceChildren(new Option('Saved runs',''));
    (payload.runs || []).forEach(run=>{
      select.append(new Option(`${run.case_id} · ${run.status} · ${run.created_at}${run.confirmation?` · ${typeof run.confirmation==='string'?run.confirmation:run.confirmation.decision}`:''}`,run.run_id));
    });
    if(selected)select.value=selected;
  }
  async function initialize() {
    const runId=new URLSearchParams(global.location.search).get('run');
    clearError();pending(true,'Loading local evidence cases and saved runs');
    const results=await Promise.allSettled([api('/api/cases'),history()]);
    if(results[0].status==='fulfilled') {
      const previous=$('case-select').value;
      state.cases=results[0].value.cases || [];
      $('case-select').replaceChildren();
      state.cases.forEach(entry=>$('case-select').append(new Option(`${entry.case_id} · ${entry.product?.liner_adjustable===false?'Fixed liner':entry.face_au_path?'Adjustable liner':'Missing face'}`,entry.case_id)));
      if(state.cases.some(entry=>entry.case_id===previous))$('case-select').value=previous;
      if(!state.run)record(null);
    } else errorMessage(results[0].reason);
    if(results[1].status==='rejected')errorMessage(results[1].reason);
    if(state.run)global.CaseAnalysis.setRun(state.run);
    pending(false);
    if(!state.run && runId) {
      record(null);
      pending(true,'Loading persisted run');
      try {record(await api(`/api/runs/${encodeURIComponent(runId)}`));$('history-select').value=runId;}catch(error){errorMessage(error);}finally{pending(false);}
    }
  }
  $('case-select').addEventListener('change',()=>{
    if(state.busy)return;clearError();record(null);$('history-select').value='';
  });
  $('analysis-trigger').addEventListener('click',async()=>{
    if(state.busy || !selectedCase())return;
    clearError();record(null);pending(true,'Request pending · awaiting the synchronous LangGraph result');
    try {record(await api('/api/runs',{method:'POST',body:JSON.stringify({case_id:selectedCase().case_id})}));await history();}
    catch(error){errorMessage(error);}finally{pending(false);}
  });
  $('history-select').addEventListener('change',async()=>{
    const id=$('history-select').value;if(!id || state.busy)return;
    clearError();record(null);pending(true,'Loading saved analysis');
    try {record(await api(`/api/runs/${encodeURIComponent(id)}`));}catch(error){errorMessage(error);}finally{pending(false);}
  });
  $('reload-history').addEventListener('click',initialize);
  for(const decision of ['confirm','reject']) $(decision==='confirm'?'confirm-run':'reject-run').addEventListener('click',async()=>{
    if(!state.run || state.busy)return;
    const runId=state.run.run_id,notes=$('confirmation-notes').value;
    clearError();pending(true,'Saving explicit review decision');
    try {record(await api(`/api/runs/${encodeURIComponent(runId)}/confirm`,{method:'POST',body:JSON.stringify({decision,notes})}));await history();}
    catch(error){errorMessage(error);global.CaseAnalysis.setRun(state.run);}finally{pending(false);}
  });
  initialize().catch(error=>{pending(false);errorMessage(error);});
  global.LiveWorkflow={state,initialize,record,api};
})(typeof window!=='undefined'?window:globalThis);
