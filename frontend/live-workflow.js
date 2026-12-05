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
      let payload;
      try {payload=await response.json();}
      catch {
        const error=new Error(`HTTP ${response.status} · invalid JSON response`);
        error.status=response.status;
        throw error;
      }
      if (!response.ok) {
        const error=new Error(typeof payload?.detail==='string'?payload.detail:`HTTP ${response.status}`);
        error.status=response.status;
        throw error;
      }
      const eligibility = response.headers?.get('X-EGRA-Confirmable');
      if (eligibility === 'true' || eligibility === 'false') {
        Object.defineProperty(payload, 'confirmable', {value: eligibility === 'true'});
      }
      return payload;
    };
  }
  if (typeof module!=='undefined' && module.exports) module.exports={createTransport};
  if (typeof document==='undefined') return;
  const $=id=>document.getElementById(id);
  const state={cases:[],run:null,view:null,busy:false,connected:false,stale:false,error:null};
  // This layer owns transport/request status after the presentation renderer has
  // hydrated a result. A saved VALID snapshot cannot overwrite OFFLINE or ERROR.
  function renderRequestStatus() {
    $('case-state').querySelector('b').textContent=!state.connected?'OFFLINE':state.busy?'PENDING':state.error?'ERROR':state.view?.actualStatus || 'READY';
    $('case-state').title=state.connected?'Local API connected':'Local API disconnected';
    if(!state.busy && state.error)$('analysis-status').textContent=state.error;
  }
  function connection(connected) {
    state.connected=connected;
    $('api-status').textContent=connected?'Local API connected':'Local API offline · Refresh to reconnect';
    renderRequestStatus();
  }
  const api=createTransport(global.fetch.bind(global),connection);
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
  function assignImage(image,url,placeholder,message) {
    image.hidden=!url; if(placeholder) {placeholder.hidden=Boolean(url);if(message)placeholder.textContent=message;}
    image.onerror=()=>{image.hidden=true;image.removeAttribute('src');if(placeholder){placeholder.hidden=false;placeholder.textContent='Schematic unavailable';}};
    if(url) image.src=url; else image.removeAttribute('src');
  }
  function media(entry,run) {
    function url(path,slot) {
      if (!run) return datasetUrl(path);
      const digest=entry?.media_sha256?.[path] || (slot==='face' && entry?.report_frame_sha256);
      return path && digest ? `/api/runs/${encodeURIComponent(run.run_id)}/media/${slot}` : null;
    }
    assignImage($('movement-frame'),url(entry?.movement_frame_path,'movement'),$('movement-placeholder'),'Synthetic movement unavailable');
    document.querySelectorAll('.frame-strip figure').forEach((figure,index)=>{
      const frame=entry?.movement_frames?.[index];
      const image=figure.querySelector('img');
      image.alt=frame?`Synthetic stair descent schematic at ${frame.time_s} s`:`Synthetic movement frame ${index+1} unavailable`;
      assignImage(image,url(frame?.path,`movement-${index+1}`),figure.querySelector('.synthetic-placeholder'),`Frame ${index+1} unavailable`);
    });
    const facial=run?.analysis?.facial;
    const faceFrame=facial?.available && entry?.frame_path && facial.frame_url===`/datasets/${entry.frame_path}`
      ? url(entry.frame_path,'face') : null;
    const faceMessage = facial?.available ? 'Representative frame unavailable' : facial ? 'Face missing' : 'Not loaded';
    assignImage($('face-frame'),faceFrame,$('face-placeholder'),faceMessage);
    const video=$('evidence-video');video.pause();
    const videoUrl=url(entry?.video_path,'video');
    video.hidden=!videoUrl;
    video.onerror=()=>{video.hidden=true;video.removeAttribute('src');};
    if(videoUrl)video.src=videoUrl;else video.removeAttribute('src');
    video.load();
  }
  function decisionLabel(confirmation) {
    const decision=typeof confirmation==='string' ? confirmation : confirmation?.decision;
    if(decision==='confirm' || decision==='confirmed')return 'Confirmed';
    if(decision==='reject' || decision==='rejected')return 'Rejected';
    return confirmation ? 'Unrecognized saved decision' : '';
  }
  function traceList(id, lines) {
    const entries=lines.map(line=>{
      const item=document.createElement('li');
      item.textContent=line;
      return item;
    });
    $(id).replaceChildren(...entries);
  }
  function observationLabel(id, observation) {
    if(observation?.modality==='text')return `${id} “${observation.quote}” [${observation.start}, ${observation.end})`;
    if(Number.isFinite(observation?.confidence))return `${id} · confidence ${observation.confidence.toFixed(3)}`;
    if(Number.isFinite(observation?.start_s))return `${id} · ${observation.start_s}–${observation.end_s} s`;
    return id;
  }
  function renderTraceSummaries(run) {
    const execution=run?.execution;
    const count=execution?.llm_calls;
    const countLabel=Number.isInteger(count)?`${count} model call${count===1?'':'s'}`:'Call count unavailable';
    const offline=execution?.provider==='offline';
    $('analysis-mode').textContent=offline?'offline rule analysis'
      :execution?.provider?`${execution.model || execution.provider} · ${countLabel}`:'requirement analysis';
    const audit=execution?[offline?`Offline rule analysis · ${countLabel}`
      :[execution.provider,execution.model && `requested ${execution.model}`,countLabel].filter(Boolean).join(' · ')]:[];
    for(const call of Array.isArray(execution?.skill_calls)?execution.skill_calls:[]) {
      if(call?.skill)audit.push([`#${call.number} ${call.skill}`,call.outcome,
        call.receipt?.response_model && `reported model ${call.receipt.response_model}`,call.error].filter(Boolean).join(' · '));
    }
    traceList('agent-brief',audit.length?audit:[run?'Execution details unavailable.':'No run']);
    const event=run?.evidence_contract;
    const fields=Object.entries(event?.fields || {});
    if(event?.context?.activity)fields.push(['activity',event.context.activity]);
    const sources=fields.map(([key,field])=>{
      const name=key[0].toUpperCase()+key.slice(1).replaceAll('_',' ');
      const ids=Array.isArray(field?.evidence_ids)?field.evidence_ids:[];
      return [`${name} · ${field?.value ?? 'Not reported'}`,...ids.map(id=>observationLabel(id,event.observations?.[id]))].join(' · ');
    });
    if(event?.reliability?.consistency)sources.push(`Cross-modal consistency · ${event.reliability.consistency}`);
    if(run?.review_required === true)sources.push('Run review required');
    traceList('evidence-brief',sources.length?sources:[run?'See the saved observations in the full event record.':'No run']);
    const requirements=Array.isArray(run?.requirements)?run.requirements:[];
    const actions=requirements.filter(item=>item?.parameter).map(item=>{
      const provenance=state.view?.candidates.find(row=>row.id===item.module)?.provenance;
      return [`${item.parameter} · ${item.direction}`,provenance,item.reason,
        Array.isArray(item.evidence_ids) && item.evidence_ids.join(', ')].filter(Boolean).join(' — ');
    });
    traceList('requirement-brief',actions.length?actions:[run?'No recorded requirements.':'No run']);
  }
  function decisionState() {
    const valid=state.view?.valid;
    $('confirm-run').disabled=state.busy || state.stale || !state.connected || !valid;
    $('reject-run').disabled=state.busy || state.stale || !state.connected || !state.run;
    $('confirmation-notes').disabled=state.busy || !state.run;
    const confirmation=state.run?.confirmation;
    const label=decisionLabel(confirmation);
    let status='No review decision';
    if(label)status=`${label} · ${confirmation.notes || 'Saved decision'}`;
    else if(state.run)status=valid?'Awaiting explicit review':'Confirmation disabled · no valid requirement';
    $('confirmation-status').textContent=state.run && (state.stale || !state.connected)?`Cached review · ${status}`:status;
  }
  function pending(value,message) {
    state.busy=value;
    $('case-select').disabled=value; $('history-select').disabled=value; $('reload-history').disabled=value;
    global.CaseAnalysis.setPending(value,message); decisionState();
    renderRequestStatus();
  }
  function renderCurrentRun() {
    state.view=global.CaseAnalysis.setRun(state.run,selectedCase()).model;
  }
  function record(run) {
    const sameRun=Boolean(run && run.run_id===state.run?.run_id);
    const notes=$('confirmation-notes');
    const keepDraft=sameRun && notes.value!==(state.run?.confirmation?.notes || '');
    state.run=run;
    state.stale=false;
    const url=new URL(global.location.href);
    if(run)url.searchParams.set('run',run.run_id);else url.searchParams.delete('run');
    global.history.replaceState({},'',url);
    renderCurrentRun();
    if(run) $('case-select').value=run.case_id;
    $('history-select').value=run?.run_id || '';
    const entry=run ? run.case : selectedCase();
    media(entry,run);
    $('run-summary').textContent=run?`${run.case_id} · ${state.view.actualStatus} · ${run.created_at}\n${run.run_id}`:'No saved run';
    if(!keepDraft)notes.value=run?.confirmation?.notes || '';
    $('stage-list').replaceChildren();
    const stages=Array.isArray(run?.stages) ? run.stages : [];
    stages.filter(stage=>stage && typeof stage.name==='string').forEach(stage=>{
      const item=document.createElement('li');item.textContent=`${stage.name} · ${stage.status} · ${stage.elapsed_ms} ms — ${stage.message}`;$('stage-list').append(item);
    });
    $('requirement-record').textContent=run?JSON.stringify({requirements:run.requirements,constraints:run.constraints,solver:run.solver,validation_steps:run.validation_steps,drafts:run.drafts,reconciliation:run.reconciliation,handoff:run.handoff,display_boundary:'Hinge ROM fixed is a declared background presentation rule, not a Z3 hinge validation.'},null,2):'No run';
    $('evidence-record').textContent=run?JSON.stringify(run.evidence_contract ?? {raw_text:entry?.raw_text,semantics:run.analysis?.semantics,boundary:run.analysis?.boundary,physiology:run.analysis?.physiology,facial:run.analysis?.facial,reliability:run.analysis?.reliability,event_package:run.event_package,source_kind:run.source_kind},null,2):'No run';
    $('agent-record').textContent=run?JSON.stringify(run.execution ?? {},null,2):'No run';
    renderTraceSummaries(run);
    $('run-record').textContent=run?JSON.stringify(run,null,2):'No run';
    for(const [id,suffix] of [['export-json','export'],['export-report','report']]) {
      if(run)$(id).href=`/api/runs/${encodeURIComponent(run.run_id)}/${suffix}`;else $(id).removeAttribute('href');
      $(id).setAttribute('aria-disabled',String(!run));
    }
    decisionState();
    if(run && !sameRun) {
      document.querySelector('[data-model-part="strap"]')?.click();
    }
    renderRequestStatus();
  }
  async function history(selected=state.run?.run_id) {
    const payload=await api('/api/runs');const select=$('history-select');
    select.replaceChildren(new Option('Saved runs',''));
    (payload.runs || []).forEach(run=>{
      const label=decisionLabel(run.confirmation);
      select.append(new Option(`${run.case_id} · ${run.status} · ${run.created_at}${label?` · ${label}`:''}`,run.run_id));
    });
    if(selected)select.value=selected;
  }
  async function initialize() {
    if(state.busy)return;
    const runId=new URLSearchParams(global.location.search).get('run') || state.run?.run_id;
    clearError();pending(true,'Loading local evidence cases and saved runs');
    const requests=[api('/api/cases'),history(runId)];
    if(runId)requests.push(api(`/api/runs/${encodeURIComponent(runId)}`));
    const results=await Promise.allSettled(requests);
    if(results[0].status==='fulfilled') {
      const previous=$('case-select').value;
      state.cases=results[0].value.cases || [];
      $('case-select').replaceChildren();
      state.cases.forEach(entry=>$('case-select').append(new Option(`${entry.case_id} · ${entry.product?.liner_adjustable===false?'Fixed liner':entry.face_au_path?'Adjustable liner':'Missing face'}`,entry.case_id)));
      if(state.cases.some(entry=>entry.case_id===previous))$('case-select').value=previous;
    }
    const detail=results[2];
    if(detail?.status==='fulfilled'){
      record(detail.value);
    } else if(detail?.status==='rejected' && [404,422].includes(detail.reason.status)){
      record(null);
    } else if(state.run){
      state.stale=true;
      renderCurrentRun();
    } else if(!runId){
      record(null);
    }
    connection(results.some(result=>result.status==='fulfilled' || result.reason?.status));
    const failures=results.filter(result=>result.status==='rejected');
    if(failures.length)errorMessage(new Error([...new Set(failures.map(result=>result.reason.message))].join(' · ')));
    pending(false);
  }
  $('case-select').addEventListener('change',()=>{
    if(state.busy)return;clearError();record(null);
  });
  $('analysis-trigger').addEventListener('click',async()=>{
    if(state.busy || !selectedCase())return;
    clearError();record(null);pending(true,'Request pending · awaiting the synchronous LangGraph result');
    try {record(await api('/api/runs',{method:'POST',body:JSON.stringify({case_id:selectedCase().case_id})}));await history();}
    catch(error){errorMessage(error);}finally{pending(false);}
  });
  $('history-select').addEventListener('change',async()=>{
    const id=$('history-select').value;if(state.busy)return;
    clearError();record(null);if(!id)return;
    pending(true,'Loading saved analysis');
    try {record(await api(`/api/runs/${encodeURIComponent(id)}`));}catch(error){errorMessage(error);}finally{pending(false);}
  });
  $('reload-history').addEventListener('click',initialize);
  for(const decision of ['confirm','reject']) $(decision==='confirm'?'confirm-run':'reject-run').addEventListener('click',async()=>{
    if(!state.run || state.busy || state.stale || !state.connected || (decision==='confirm' && !state.view?.valid))return;
    const runId=state.run.run_id,notes=$('confirmation-notes').value;
    clearError();pending(true,'Saving explicit review decision');
    try {
      let saved;
      try {
        saved=await api(`/api/runs/${encodeURIComponent(runId)}/confirm`,{method:'POST',body:JSON.stringify({decision,notes})});
      } catch(error) {
        if(error.status===404)record(null);
        else {
          if(!error.status || error.status===409 || error.status>=500)state.stale=true;
          renderCurrentRun();
        }
        throw error;
      }
      record(saved);
      await history();
    } catch(error){errorMessage(error);}finally{pending(false);}
  });
  initialize().catch(error=>{pending(false);errorMessage(error);});
  global.LiveWorkflow={state,initialize,record,api};
})(typeof window!=='undefined'?window:globalThis);
