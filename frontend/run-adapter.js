(function (global) {
  'use strict';
  // Presentation geometry from the preserved terminology-final workspace.
  // Hinge is a declared display boundary, not a computed Z3 condition.
  const graph = {
    nodes: [
      {id:'compression',label:'Localized pressure',labelLines:['Localized','pressure'],labelX:0,labelAnchor:'middle',kind:'event',x:36,y:70},
      {id:'hinge',label:'Hinge ROM fixed',labelY:34,kind:'fixed',x:92,y:160,pathType:'context'},
      {id:'strap',label:'Medial strap',kind:'adjustable',x:250,y:24,pathType:'direct'},
      {id:'cushion',label:'Medial cushion pad',kind:'adjustable',x:250,y:94,pathType:'supporting'},
      {id:'liner',label:'Anti-slip liner',kind:'adjustable',x:250,y:160,pathType:'reconciled'},
      {id:'preload',label:'Preload ↓',labelY:-26,kind:'action',x:470,y:24,pathType:'direct'},
      {id:'area',label:'Contact area ↑',kind:'action',x:470,y:94,pathType:'supporting'},
      {id:'retention',label:'Retention ↑',kind:'action',x:470,y:160,pathType:'reconciled'}
    ],
    edges: [
      {source:'compression',target:'strap',kind:'evidence',pathType:'direct'},
      {source:'strap',target:'preload',kind:'selected',pathType:'direct'},
      {source:'compression',target:'cushion',kind:'evidence',pathType:'supporting'},
      {source:'cushion',target:'area',kind:'available',pathType:'supporting'},
      {source:'preload',target:'liner',kind:'dependency',pathType:'reconciled',route:'compensation'},
      {source:'liner',target:'retention',kind:'available',pathType:'reconciled'},
      {source:'hinge',target:'cushion',kind:'preservation',pathType:'context'}
    ]
  };
  const specs = [
    {id:'strap',backendId:'REQ-STRAP',number:'01',module:'Medial strap',parameter:'Preload',key:'strap_preload',direction:'Decrease',delta:-1,rule:'D1_CONTACT_RELIEF',grounding:'direct',goal:'Relieve localized medial pressure'},
    {id:'cushion',backendId:'REQ-CUSHION',number:'02',module:'Medial cushion pad',parameter:'Contact area',key:'cushion_contact_area',direction:'Increase',delta:1,rule:'D2_CONTACT_AREA',grounding:'supporting',goal:'Distribute focal contact load'},
    {id:'liner',backendId:'REQ-LINER',number:'03',module:'Anti-slip liner',parameter:'Retention',key:'liner_retention',direction:'Increase',delta:1,rule:'D4_RETENTION_COMPENSATION',grounding:'reconciled',goal:'Preserve brace retention'}
  ];
  const gates = [{id:'evidence',label:'Evidence Link'},{id:'boundary',label:'Product Boundary'},{id:'stability',label:'Stable Support'}];
  const capitalize = value => value ? String(value)[0].toUpperCase()+String(value).slice(1) : 'Not loaded';
  const windowLabel = boundary => Number.isFinite(boundary?.start) && Number.isFinite(boundary?.end) ? `${boundary.start.toFixed(1)}–${boundary.end.toFixed(1)} s` : 'Event window unavailable';

  function derivePhaseRail(records = []) {
    const names = ['localize', 'ground', 'formulate', 'validate'];
    const stages = names.map(name => records.findLast(stage => stage?.name === name));
    const firstIncomplete = stages.findIndex(stage => stage?.status !== 'completed');
    const completed = firstIncomplete === -1 ? stages.length : firstIncomplete;
    return { stages, progress: Math.max(0, completed - 1) * 100 / (names.length - 1) };
  }

  function moduleStates(entry, boundary) {
    const states = {};
    for (const name of ['strap', 'cushion', 'liner', 'hinge']) {
      if (boundary) {
        const part = boundary.modules?.[name];
        if (part?.installed === false) states[name] = 'absent';
        else if (part?.installed !== true || typeof part.adjustable !== 'boolean') states[name] = 'unknown';
        else states[name] = part.adjustable ? 'adjustable' : 'fixed';
        continue;
      }
      // Older snapshots predate the resolved boundary. Use their recorded product declaration.
      const product = entry.product;
      if (!product) states[name] = 'unknown';
      else if (Array.isArray(product.installed_modules) && !product.installed_modules.includes(name)) states[name] = 'absent';
      else if (name === 'hinge') states[name] = 'fixed';
      else if (name !== 'liner') states[name] = 'adjustable';
      else if (typeof product.liner_adjustable === 'boolean') states[name] = product.liner_adjustable ? 'adjustable' : 'fixed';
      else states[name] = 'unknown';
    }
    return states;
  }

  function sameAction(a,b) {
    return a && b && ['module','parameter','direction'].every(key=>a[key]===b[key]);
  }

  function draftSource(requirement, drafts) {
    let previous=null, previousVersion=null, label='Not recorded', detail='';
    for(const draft of drafts) {
      const current=Array.isArray(draft?.requirements) && draft.requirements.find(item=>item?.id===requirement.id);
      if(!current || !Number.isInteger(draft.version) || !['initial','reconciled'].includes(draft.kind)) {
        previous=null; previousVersion=draft?.version; label='Not recorded'; detail='';
        continue;
      }
      const change=!previous?'added':sameAction(previous,current)?'preserved':'revised';
      const basis=current.reconciliation_basis;
      if(basis && basis.source_draft_version===previousVersion && basis.change!==change) {
        label='Not recorded'; detail='';
      } else if(change!=='preserved') {
        label=draft.kind==='initial'?'Initial Draft':'Reconciliation';
        detail=`${label} v${draft.version}${draft.kind==='reconciled'?' · '+change:''}`;
      } else if(detail) {
        detail+=` · preserved in v${draft.version}`;
      }
      previous=current;
      previousVersion=draft.version;
    }
    if(!sameAction(previous,requirement)){ label='Not recorded'; detail=''; }
    return {draftOrigin:label,provenance:`${detail || 'Draft origin not recorded'} · Evidence origin: ${requirement.origin || 'not recorded'}`};
  }

  function boundaryGraph(states, sensation, hasRun, candidates) {
    const productGraph = structuredClone(graph);
    const compression = productGraph.nodes.find(node => node.id === 'compression');
    if (!hasRun || sensation !== 'pressure') {
      compression.labelLines = hasRun ? ['Pressure', 'unavailable'] : ['Contact', 'pressure'];
      compression.label = compression.labelLines.join(' ');
    }
    const affectedNodes = {strap: ['strap','preload'], cushion: ['cushion','area'], liner: ['liner','retention'], hinge: ['hinge']};
    for(const row of candidates) {
      const [part,action]=affectedNodes[row.id];
      for(const node of productGraph.nodes.filter(node=>node.id===part || node.id===action)) {
        node.provenance=row.provenance;
        if(node.id===action && row.draftOrigin==='Reconciliation')node.pathType='reconciled';
      }
      const edge=productGraph.edges.find(edge=>edge.source===part && edge.target===action);
      edge.provenance=row.provenance;
      if(row.draftOrigin==='Reconciliation')edge.pathType='reconciled';
    }
    const blocked = new Set();
    for (const [name, state] of Object.entries(states)) {
      if (state === 'adjustable' || (name === 'hinge' && state === 'fixed')) continue;
      for (const id of affectedNodes[name]) {
        const node = productGraph.nodes.find(item => item.id === id);
        node.kind = 'blocked';
        node.pathType = 'context';
        blocked.add(id);
        if (id === name) {
          if (name === 'hinge') node.label = 'Hinge';
          node.labelLines = [node.label, capitalize(state)];
          node.label = node.labelLines.join(' · ');
        }
      }
    }
    for (const edge of productGraph.edges) {
      if (blocked.has(edge.source) || blocked.has(edge.target)) {
        edge.kind = 'blocked';
        edge.pathType = 'context';
      }
    }
    return productGraph;
  }

  function adaptRun(run, selectedCase) {
    const entry = (run ? run.case : selectedCase) || {}, analysis = run?.analysis || {}, facial = analysis.facial || {}, reliability = analysis.reliability || {};
    const eventSide = analysis.semantics?.reported_side || entry.side;
    const records = Array.isArray(run?.stages) ? run.stages : [];
    const drafts = Array.isArray(run?.drafts) ? run.drafts : [];
    const phaseRail = derivePhaseRail(records);
    const parts = moduleStates(entry, run?.context?.product_boundary);
    const trace = Array.isArray(run?.constraints) ? run.constraints : [];
    const requirements = Array.isArray(run?.requirements) ? run.requirements : [];
    const evidenceItems = Array.isArray(analysis.evidence) ? analysis.evidence : [];
    const hasVerdict = run != null && Object.hasOwn(run, 'confirmable');
    const certified = hasVerdict && run.confirmable === true && run.status === 'VALID';
    const constraints = new Map(trace.map(item => [item?.id, item]));
    const evidence = new Set(evidenceItems.map(item => item?.id).filter(Boolean));
    function check(ids) {
      if (certified) return 'pass';
      if (ids.every(id => constraints.get(id)?.satisfied === true)) return 'pass';
      return ids.some(id => constraints.get(id)?.satisfied === false) ? 'blocked' : 'unavailable';
    }
    const candidates = specs.flatMap(spec => {
      const requirement = requirements.find(item => item?.id === spec.backendId);
      if (!requirement) return [];
      const ids = requirement.evidence_ids;
      const displayMatches = requirement.module === spec.id && requirement.parameter === spec.key
        && requirement.direction === spec.direction.toLowerCase() && requirement.origin === (spec.id === 'liner' ? 'reconciled' : 'direct')
        && Array.isArray(ids) && ids.length > 0 && ids.every(id => typeof id === 'string' && id.length > 0);
      const linked = displayMatches && (certified || (requirement.rule_id === spec.rule && ids.every(id => evidence.has(id))));
      const boundaryIds = spec.id === 'liner' ? ['H_DOMAIN','E_ADJUSTABLE','H_FIXED_LINER'] : ['H_DOMAIN',spec.rule];
      const states = {
        evidence: linked ? check(['E_CONTACT',spec.rule]) : 'unavailable',
        boundary: parts[spec.id] === 'adjustable' ? check(boundaryIds) : parts[spec.id] === 'unknown' ? 'unavailable' : 'blocked',
        stability: check(['E_MIGRATION','D3_STABILIZATION','D4_RETENTION_COMPENSATION'])
      };
      const selected = run.status === 'VALID' && run.solver?.status === 'sat' && run.solver?.model?.[spec.key] === spec.delta
        && requirement.status === 'validated' && Object.values(states).every(value => value === 'pass');
      const outcome = selected ? 'selected' : Object.values(states).includes('blocked') ? 'blocked' : 'unavailable';
      return [{id:spec.id,label:`${spec.module} · ${spec.parameter} ${spec.delta<0?'↓':'↑'}`,
        ...draftSource(requirement,drafts),outcome,gates:states}];
    });
    const allDrawable = candidates.length > 0 && candidates.length === requirements.length
      && candidates.every(row => row.outcome === 'selected');
    let valid = certified && allDrawable;
    if (!hasVerdict && allDrawable) {
      // Offline snapshots have no server verdict. Only the recorded, supported rule set can certify them.
      let matchesDraft;
      if (run.workflow_version === 5) {
        const final = drafts.at(-1);
        const step = run.validation_steps?.at(-1);
        matchesDraft = step?.status === 'VALID' && step.solver_status === 'sat' && final?.version === step.draft_version
          && Array.isArray(final?.requirements) && final.requirements.length === requirements.length
          && requirements.every(item => final.requirements.some(other => other.id === item.id && sameAction(other,item)));
      } else {
        const migration = entry.participant?.prior_migration;
        const expected = migration ? specs : specs.slice(0, 2);
        matchesDraft = typeof migration === 'boolean' && expected.length === candidates.length
          && expected.every(spec => candidates.some(row => row.id === spec.id));
      }
      valid = matchesDraft && specs.every(spec => run.solver.model[spec.key] ===
          (candidates.some(row => row.id === spec.id) ? spec.delta : 0))
        && phaseRail.stages[3]?.status === 'completed' && constraints.size === trace.length
        && check(['H_FIXED_LINER','D5_NO_UNNEEDED_CHANGE']) === 'pass'
        && trace.every(item => item?.satisfied === true);
    }
    // Overall run validity is mandatory; a partially passing row cannot select a mesh.
    if (!valid) candidates.forEach(item=>{if(item.outcome==='selected') item.outcome='unavailable';});
    const actualStatus = !run ? 'READY' : valid ? 'VALID'
      : ['UNRESOLVED','RECOVER','NO_DISCOMFORT'].includes(run.status) ? run.status : 'UNVERIFIED';
    const productGraph = boundaryGraph(parts, analysis.semantics?.sensation, Boolean(run),candidates);
    const triggerPhase = analysis.semantics?.trigger_phase ?? run?.event_package?.fields?.trigger_phase?.value;
    const matches = Array.isArray(run?.retrieval?.matches) ? run.retrieval.matches.filter(Boolean) : [];
    const retrievalStage = records.findLast(stage => stage?.name === 'retrieve');
    let matchStatus = 'Not loaded';
    if (retrievalStage?.status === 'skipped') matchStatus = 'Skipped';
    else if (matches.length) matchStatus = `${matches.length} matched`;
    else if (Array.isArray(run?.retrieval?.matches)) matchStatus = 'Unmatched';
    let riskLabel = 'Not loaded';
    if ([4,5].includes(run?.workflow_version) || [2,3].includes(run?.evidence_contract?.schema_version)) {
      const risk = run.evidence_contract?.reliability?.risk;
      riskLabel = risk === true ? 'Flagged' : risk === false ? 'Not flagged' : 'Not assessed';
    }
    else if (reliability.risk === true) riskLabel = 'Review required';
    else if (run?.review_required === true) riskLabel = 'Run review required';
    else if (reliability.risk === false) riskLabel = 'Not flagged';
    const details = matches.map(item=>`${item.case_id || item.id} · ${item.origin==='confirmed_memory'?'Confirmed memory':'Declared demo reference'} · overlap ${Number(item.score ?? item.fit ?? 0).toFixed(3)}`);
    const selectedRequirements = valid ? candidates.map(row => {
      const spec = specs.find(item => item.id === row.id);
      const record = requirements.find(item => item.id === spec.backendId);
      return {...spec, goal:record.design_goal || spec.goal, record, evidenceIds: record.evidence_ids, draftOrigin:row.draftOrigin, provenance:row.provenance};
    }) : [];
    const primary = selectedRequirements[0];
    const model = {
      actualStatus,valid,phaseRail,hasReconciledDraft:drafts.some(draft=>draft?.kind==='reconciled'),
      session:{id:entry.case_id || run?.case_id || 'Unavailable',task:`${entry.task || 'Recorded movement'} · ${entry.side || 'unknown'} knee · ${entry.configuration || 'unknown'}`},
      event:{window:windowLabel(analysis.boundary),summary:entry.raw_text || 'Raw text unavailable',location:analysis.semantics?.location ? `${eventSide ? capitalize(eventSide)+' ' : ''}${analysis.semantics.location}` : 'Not loaded',trigger_phase:triggerPhase ? capitalize(triggerPhase) : run ? 'Not reported' : 'Not loaded',sensation:capitalize(analysis.semantics?.sensation),severity:capitalize(analysis.physiology?.severity),reliability:[
        {id:'facial',label:facial.available === true ? `Available · PSPI ${Number.isFinite(facial.pspi) ? facial.pspi.toFixed(1) : 'unavailable'}` : facial.available === false ? 'Missing' : 'Not loaded'},
        {id:'modal',label:capitalize(reliability.consistency)},
        {id:'risk',label:riskLabel}
      ]},
      contextModules:[
        {id:'profile',label:'Participant Prior',status:entry.participant?.id || 'Not loaded',details:[`${entry.participant?.id || 'Participant unavailable'} · synthetic participant`,entry.participant?.prior_migration ? 'Declared prior: brace migration' : 'No declared migration prior',`Current task: ${entry.task || 'unknown'} · ${entry.side || 'unknown'} knee · ${entry.configuration || 'unknown'}`]},
        {id:'memory',label:'Case Match',status:matchStatus,details:details.length ? details : ['No returned case match']},
        {id:'boundary',label:'Product Boundary',status:run ? `Liner ${parts.liner}` : 'Not loaded',details:[]}
      ],
      productGraph,constraintGates:gates,candidates,
      requirements:selectedRequirements,
      validatedRequirement:primary ? {
        module:primary.module, parameter:primary.parameter, direction:primary.direction, goal:primary.goal,
        preservation:selectedRequirements.some(item => item.id === 'liner') ? 'Brace retention' : undefined,
        evidenceIds:primary.evidenceIds, trace:'Complete', details:[run.solver.message,primary.record.reason].filter(Boolean)
      } : {trace:run ? actualStatus : 'Pending',details:[actualStatus === 'UNVERIFIED' ? 'The saved result lacks a consistent validation record.' : run?.solver?.message || 'Run the analysis to view its result.','No validated adjustment is available.']}
    };
    const chart = analysis.chart;
    const data = chart ? {series:{time:chart.times,signal:chart.raw,rms:chart.rms},peakWindow:analysis.boundary} : null;
    return {model,data,valid};
  }
  const api = {adaptRun,specs,windowLabel,derivePhaseRail};
  global.RunAdapter=api;
  if (typeof module!=='undefined' && module.exports) module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
