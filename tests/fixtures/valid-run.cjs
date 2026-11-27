'use strict';

// A small synthetic result in the earlier saved format, before resolved product boundaries.
module.exports = function validRun() {
  const rules = [
    ['REQ-STRAP', 'strap', 'strap_preload', 'decrease', 'direct', 'D1_CONTACT_RELIEF'],
    ['REQ-CUSHION', 'cushion', 'cushion_contact_area', 'increase', 'direct', 'D2_CONTACT_AREA'],
    ['REQ-LINER', 'liner', 'liner_retention', 'increase', 'reconciled', 'D4_RETENTION_COMPENSATION'],
  ];
  const constraintIds = ['H_DOMAIN','E_CONTACT','E_MIGRATION','E_ADJUSTABLE',
    'D1_CONTACT_RELIEF','D2_CONTACT_AREA','D3_STABILIZATION','D4_RETENTION_COMPENSATION',
    'H_FIXED_LINER','D5_NO_UNNEEDED_CHANGE'];
  return {
    status: 'VALID', case_id: 'A24',
    case: {
      case_id: 'A24', source_kind: 'synthetic', raw_text: '下楼梯时左膝压迫，绑带勒得太紧',
      side: 'left', task: 'stair descent', configuration: 'C2',
      participant: { id: 'SYN-A24', prior_migration: true }, product: { liner_adjustable: true },
    },
    analysis: {
      boundary: { start: 9.006, end: 16.51 }, physiology: { severity: 'moderate' },
      facial: { available: true, pspi: 6.2 }, reliability: { consistency: 'supported', risk: false },
      evidence: [{ id: 'TXT_FACTOR' }, { id: 'EMG_SEVERITY' }],
      semantics: { location: 'medial knee contact', sensation: 'pressure', activity: 'stair descent' },
      chart: { times: [0,12,24], raw: [0,.2,0], rms: [.01,.12,.01] },
    },
    requirements: rules.map(([id, module, parameter, direction, origin, rule_id]) => ({
      id, module, parameter, direction, origin, rule_id, status: 'validated', evidence_ids: ['TXT_FACTOR','EMG_SEVERITY'],
    })),
    constraints: constraintIds.map(id => ({ id, satisfied: true })),
    solver: { status: 'sat', model: { strap_preload: -1, cushion_contact_area: 1, liner_retention: 1 }, message: 'sat' },
    stages: ['localize','ground','formulate','validate'].map(name => ({ name, status: 'completed', elapsed_ms: 1, message: 'Complete' })),
    retrieval: { matches: [{ case_id: 'DECLARED', origin: 'declared_demo_reference', score: 1 }] },
  };
};
