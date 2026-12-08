(function (global) {
  'use strict';
  const root = document.getElementById('candidate-paths');
  if (!root) return;
  const make = (tag,cls,text) => {
    const node = document.createElement(tag); if(cls) node.className=cls;
    if(text!==undefined) node.textContent=text; return node;
  };
  const icon = kind => {
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24'); svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS('http://www.w3.org/2000/svg','path');
    path.setAttribute('d',{
      direct:'M4 12h15m-6-6 6 6-6 6',
      supporting:'m5 9 7-5 7 5-7 5-7-5Zm0 6 7 5 7-5',
      reconciled:'M20 7H8a4 4 0 0 0 0 8h8M16 3l4 4-4 4M8 11l-4 4 4 4',
      check:'m5 12 4 4L19 6',
      unavailable:'M12 5v9m0 4v1',
    }[kind] || 'M12 5v9m0 4v1');
    svg.append(path); return svg;
  };
  function render(model) {
  const rows = global.SolverVisuals.deriveCheckRows(model?.candidates || [],model?.constraintGates || []);
  root.replaceChildren();
  rows.forEach(row=>{
    const item=make('div',`paths-row ${row.outcome==='Selected'?`grounding-${row.kind}`:'is-blocked'}`); item.dataset.pathId=row.id;
    const name=make('div','paths-name'); name.append(make('strong','',row.module),make('small','',row.adjustment));
    const grounding=make('span',`grounding-badge is-${row.kind}`); grounding.append(icon(row.kind),make('span','',row.grounding));
    grounding.title=row.provenance;
    grounding.setAttribute('aria-label',row.provenance);
    const fit=make('span',`constraint-fit ${row.constraintFit==='Satisfied'?'is-satisfied':'needs-review'}`);
    fit.append(icon(row.constraintFit==='Satisfied'?'check':'unavailable'),make('span','',row.constraintFit));
    const outcome=make('span',`paths-outcome ${row.outcome==='Selected'?'is-selected':''}`,row.outcome);
    item.append(name,grounding,fit,outcome); root.append(item);
  });
  }
  global.MechanismPaths = {render};
})(typeof window !== 'undefined' ? window : globalThis);
