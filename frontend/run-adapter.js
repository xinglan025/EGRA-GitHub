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
  function adaptRun(run, selectedCase) {
    const entry = run?.case || selectedCase || {}, analysis = run?.analysis || {}, facial = analysis.facial || {}, reliability = analysis.reliability || {};
    const constraints = new Map((run?.constraints || []).map(item=>[item.id,item]));
    const evidence = new Set((analysis.evidence || []).map(item=>item.id));
    const check = ids => ids.length && ids.every(id=>constraints.get(id)?.satisfied === true) ? 'pass' : ids.some(id=>constraints.get(id)?.satisfied === false) ? 'blocked' : 'unavailable';
    const candidates = specs.flatMap(spec=>{
      const requirement = (run?.requirements || []).find(item=>item.id===spec.backendId);
      if (!requirement) return [];
      const linked = requirement.rule_id===spec.rule && requirement.module===spec.id && requirement.parameter===spec.key && requirement.direction===spec.direction.toLowerCase() && requirement.origin===(spec.id==='liner'?'reconciled':'direct') && requirement.evidence_ids?.length && requirement.evidence_ids.every(id=>evidence.has(id));
      const states = {
        evidence: linked ? check(['E_CONTACT',spec.rule]) : 'unavailable',
        boundary: check(spec.id==='liner' ? ['H_DOMAIN','E_ADJUSTABLE','H_FIXED_LINER'] : ['H_DOMAIN',spec.rule]),
        stability: check(['E_MIGRATION','D3_STABILIZATION','D4_RETENTION_COMPENSATION'])
      };
      const selected = run.status==='VALID' && run.solver?.status==='sat' && run.solver?.model?.[spec.key]===spec.delta && requirement.status==='validated' && Object.values(states).every(value=>value==='pass');
      return [{id:spec.id,label:`${spec.module} · ${spec.parameter} ${spec.delta<0?'↓':'↑'}`,grounding:spec.grounding,outcome:selected?'selected':Object.values(states).includes('blocked')?'blocked':'unavailable',gates:states}];
    });
    const needsLiner = entry.participant?.prior_migration !== false;
    const expected = needsLiner ? specs : specs.slice(0, 2);
    const hasExpectedRequirements = candidates.length === expected.length && run?.requirements?.length === expected.length
      && expected.every(spec => candidates.some(item => item.id === spec.id && item.outcome === 'selected'));
    const valid = run?.status === 'VALID' && run.solver?.status === 'sat' && hasExpectedRequirements
      && (needsLiner || run.solver.model?.liner_retention === 0)
      && (run.constraints || []).length > 0 && run.constraints.every(item => item.satisfied === true);
    // Overall run validity is mandatory; a partially passing row cannot select a mesh.
    if (!valid) candidates.forEach(item=>{if(item.outcome==='selected') item.outcome='unavailable';});
    const productGraph = JSON.parse(JSON.stringify(graph));
    if (entry.product?.liner_adjustable === false) {
      productGraph.nodes.filter(item=>item.id==='liner'||item.id==='retention').forEach(item=>item.kind='blocked');
      productGraph.edges.filter(item=>item.target==='liner'||item.source==='liner').forEach(item=>item.kind='blocked');
    }
    if (!run) productGraph.nodes.find(item=>item.id==='compression').labelLines=['Contact','pressure'];
    if (run && analysis.semantics?.sensation!=='pressure') productGraph.nodes.find(item=>item.id==='compression').labelLines=['Pressure','unavailable'];
    const matches = run?.retrieval?.matches || [], details = matches.map(item=>`${item.case_id || item.id} · ${item.origin==='confirmed_memory'?'Confirmed memory':'Declared demo reference'} · overlap ${Number(item.score ?? item.fit ?? 0).toFixed(3)}`);
    const model = {
      actualStatus:run?.status || 'READY',valid,
      session:{id:entry.case_id || 'Unavailable',task:`${entry.task || 'Recorded movement'} · ${entry.side || 'unknown'} knee · ${entry.configuration || 'unknown'}`},
      event:{window:windowLabel(analysis.boundary),summary:entry.raw_text || 'Raw text unavailable',location:analysis.semantics?.location ? `${entry.side ? capitalize(entry.side)+' ' : ''}${analysis.semantics.location}` : 'Not loaded',activity:capitalize(analysis.semantics?.activity),sensation:capitalize(analysis.semantics?.sensation),severity:capitalize(analysis.physiology?.severity),reliability:[
        {id:'facial',label:run ? facial.available ? `Available · PSPI ${Number(facial.pspi).toFixed(1)}` : 'Missing' : 'Not loaded'},
        {id:'modal',label:capitalize(reliability.consistency)},
        {id:'risk',label:run ? reliability.risk ? 'Review required' : 'Not flagged' : 'Not loaded'}
      ]},
      contextModules:[
        {id:'profile',label:'Participant Prior',status:entry.participant?.id || 'Not loaded',details:[`${entry.participant?.id || 'Participant unavailable'} · synthetic participant`,entry.participant?.prior_migration ? 'Declared prior: brace migration' : 'No declared migration prior',`Current task: ${entry.task || 'unknown'} · ${entry.side || 'unknown'} knee · ${entry.configuration || 'unknown'}`]},
        {id:'memory',label:'Case Match',status:run ? matches.length ? `${matches.length} matched` : 'Unmatched' : 'Not loaded',details:details.length ? details : ['No returned case match']},
        {id:'boundary',label:'Product Boundary',status:run ? entry.product?.liner_adjustable===false ? 'Liner fixed' : 'Liner adjustable' : 'Not loaded',details:[]}
      ],
      productGraph,constraintGates:gates,candidates,
      requirements:valid ? expected.map(spec=>({...spec,evidenceIds:run.requirements.find(item=>item.id===spec.backendId).evidence_ids})) : [],
      validatedRequirement:valid ? {module:'Medial Strap',parameter:'Preload',direction:'Decrease',goal:specs[0].goal,preservation:'Brace retention',evidenceIds:run.requirements.find(item=>item.id===specs[0].backendId).evidence_ids,trace:'Complete',details:[run.solver.message,'Hinge ROM fixed is a declared background display rule; Z3 validates only the returned finite design deltas.']} : {trace:run ? run.status : 'Pending',details:[run?.solver?.message || 'Run the real offline analysis.','No valid requirement; CAD remains neutral.']}
    };
    const chart = analysis.chart;
    const data = chart ? {series:{time:chart.times,signal:chart.raw,rms:chart.rms},peakWindow:analysis.boundary} : null;
    return {model,data,valid};
  }
  const api = {adaptRun,specs,windowLabel};
  global.RunAdapter=api;
  if (typeof module!=='undefined' && module.exports) module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
