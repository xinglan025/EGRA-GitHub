(function (global) {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  function selectedEdge(candidateId, edge) {
    const adjustment = {strap:'preload',cushion:'area',liner:'retention'}[candidateId];
    if (adjustment && ((edge.source === candidateId && edge.target === adjustment) ||
      (edge.source === 'device' && edge.target === candidateId))) return true;
    if (candidateId === "strap") {
      return ["compression->strap", "device->strap", "strap->tension"].includes(
        `${edge.source}->${edge.target}`
      );
    }
    if (candidateId === "cushion") {
      return ["device->cushion", "cushion->compliance"].includes(
        `${edge.source}->${edge.target}`
      );
    }
    return false;
  }

  function deriveBoundaryState(graph, candidateId) {
    return {
      nodes: graph.nodes.map((node) => ({
        ...node,
        state:
          node.kind === "blocked"
            ? "blocked"
            : node.kind === "fixed"
              ? "fixed"
            : node.id === candidateId ||
                (candidateId === "strap" && node.id === "tension") ||
                (candidateId === "cushion" && node.id === "compliance") ||
                node.id === {strap:'preload',cushion:'area',liner:'retention'}[candidateId]
              ? "selected"
              : "available",
      })),
      edges: graph.edges.map((edge) => ({
        ...edge,
        state:
          edge.kind === "blocked"
            ? "blocked"
            : selectedEdge(candidateId, edge)
              ? "selected"
              : "available",
      })),
    };
  }

  function nodeMarker(node) {
    return node?.kind === "fixed" ? "lock" : null;
  }

  function svgElement(name, attributes = {}) {
    const element = document.createElementNS(SVG_NS, name);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, value));
    return element;
  }

  function boundaryEdgePath(edge, source, target) {
    if (edge.route === 'compensation') {
      // Finish on the upper-right rim. The cubic and final stem share the same
      // tangent, unlike the previous 20-unit bend squeezed into 2 vertical units.
      const railY = target.y - 20;
      return `M ${source.x+18} ${source.y} C 552 ${source.y}, 552 45, 552 68 L 552 117 Q 552 ${railY}, 529 ${railY} L ${target.x+40} ${railY} C ${target.x+32} ${railY}, ${target.x+26} ${railY}, ${target.x+20} ${target.y-16} L ${target.x+14} ${target.y-12}`;
    }
    const midpoint = (source.x + target.x) / 2;
    return `M ${source.x+18} ${source.y} C ${midpoint} ${source.y}, ${midpoint} ${target.y}, ${target.x-18} ${target.y}`;
  }

  function renderBoundaryGraph(svg, graphState) {
    svg.setAttribute('viewBox', graphState.edges.some(edge=>edge.route==='compensation') ? '0 -24 570 218' : '0 -24 540 218');
    const edgesLayer = svg.querySelector(".graph-edges");
    const nodesLayer = svg.querySelector(".graph-nodes");
    edgesLayer.replaceChildren();
    nodesLayer.replaceChildren();
    const nodeById = new Map(graphState.nodes.map((node) => [node.id, node]));
    let defs = svg.querySelector('defs');
    if (!defs) { defs = svgElement('defs'); svg.prepend(defs); }
    defs.replaceChildren();
    for (const [type,color] of Object.entries({direct:'#147d74',supporting:'#81afa6',reconciled:'#bb8555'})) {
      const marker = svgElement('marker',{id:`route-arrow-${type}`,viewBox:'0 0 8 8',refX:7,refY:4,markerWidth:5,markerHeight:5,orient:'auto',markerUnits:'strokeWidth'});
      marker.append(svgElement('path',{d:'M1 1L7 4L1 7',fill:'none',stroke:color,'stroke-width':1.3})); defs.append(marker);
    }

    graphState.edges.forEach((edge) => {
      const source = nodeById.get(edge.source);
      const target = nodeById.get(edge.target);
      const path = svgElement("path", {
        d: boundaryEdgePath(edge,source,target),
        class: `graph-edge is-${edge.state} route-${edge.pathType || 'legacy'}`,
        "data-edge": `${edge.source}-${edge.target}`,
      });
      if (edge.pathType && edge.pathType !== 'context') path.setAttribute('marker-end',`url(#route-arrow-${edge.pathType})`);
      if(edge.provenance) {
        const title=svgElement('title'); title.textContent=edge.provenance; path.append(title);
      }
      edgesLayer.append(path);
    });

    graphState.nodes.forEach((node) => {
      const group = svgElement("g", {
        class: `graph-node node-${node.kind} is-${node.state} route-${node.pathType || 'legacy'}`,
        transform: `translate(${node.x} ${node.y})`,
        "data-node": node.id,
        role: "img",
        "aria-label": [node.label,node.state,node.provenance].filter(Boolean).join(', '),
      });
      if(node.provenance) {
        const title=svgElement('title'); title.textContent=node.provenance; group.append(title);
      }
      // Give the device root a clear visual anchor while keeping every other
      // module node on the same 18px radius scale.
      group.append(svgElement("circle", { r: 18 }));
      if (nodeMarker(node)) {
        const lock = svgElement("path", {
          class: "graph-lock",
          d: "M -5 2 V -4 A 5 5 0 0 1 5 -4 V 2 M -7 2 H 7 V 11 H -7 Z",
          "aria-hidden": "true",
        });
        group.append(lock);
      }
      const label = svgElement("text", {
        x: node.labelX ?? (node.id === "compression" ? -32 : node.id === "frame" ? 14 : node.id === "geometry" ? -20 : 0),
        y: node.labelY ?? (['support','hinge'].includes(node.id) ? -26 : 34),
        "text-anchor": node.labelAnchor || (['compression', 'geometry'].includes(node.id) ? 'start' : node.id === 'frame' ? 'end' : 'middle'),
      });
      if (node.labelLines) node.labelLines.forEach((line,i)=>{
        const span = svgElement('tspan',{x:node.labelX || 0,dy:i ? '1.1em' : 0}); span.textContent=line; label.append(span);
      });
      else label.textContent = node.label;
      group.append(label);
      nodesLayer.append(group);
    });
    const fitLabels = () => {
      const scale = svg.getScreenCTM()?.a || 1;
      nodesLayer.querySelectorAll('text').forEach(text => { text.style.fontSize = `${14 / scale}px`; text.style.fontWeight = '500'; });
    };
    if (!svg.labelObserver) { svg.labelObserver = new ResizeObserver(fitLabels); svg.labelObserver.observe(svg); }
    requestAnimationFrame(fitLabels);
  }

  function deriveCheckRows(candidates, gates) {
    return candidates.map(candidate => {
      const states = gates.map(g=>candidate.gates?.[g.id]);
      const satisfied = states.length > 0 && states.every(s=>s==='pass'||s==='support');
      const blocked = states.includes('blocked');
      const grounding = candidate.draftOrigin || 'Not recorded';
      const kind = grounding==='Reconciliation'?'reconciled':grounding==='Initial Draft'?'direct':'unavailable';
      const [module,...rest] = String(candidate.label || 'Unavailable').split('·').map(s=>s.trim());
      return {id:candidate.id,module,adjustment:rest.join(' · '),grounding,kind,provenance:candidate.provenance,
        constraintFit:satisfied ? 'Satisfied' : blocked ? 'Blocked' : 'Needs review',
        outcome:blocked ? 'Blocked' : satisfied && candidate.outcome==='selected' ? 'Selected' : 'Needs review'};
    });
  }

  function deriveSolverPaths(candidates, gates) {
    return candidates.map((candidate) => {
      const visitedGates = [];
      let stopGate = null;
      for (const gate of gates) {
        const result = candidate.gates[gate.id];
        if (result === "not-run") break;
        visitedGates.push(gate.id);
        if (result === "blocked") {
          stopGate = gate.id;
          break;
        }
      }
      return {
        id: candidate.id,
        label: candidate.label,
        outcome: candidate.outcome,
        visitedGates,
        stopGate,
        gateStates: { ...candidate.gates },
      };
    });
  }

  function buildSolverLayout(gates, width = 620, height = 190, rowCount = 3) {
    const safeWidth = Math.max(520, Number(width) || 620);
    const safeHeight = Math.max(170, Number(height) || 190);
    const count = Math.max(1, Number(rowCount) || 1);
    const labelX = 8;
    const labelLaneEnd = Math.round(safeWidth * 0.28);
    const pathStartX = labelLaneEnd + 22;
    const outcomeX = safeWidth - 8;
    const outcomeWidth = 104;
    const gateStart = pathStartX + 30;
    const gateEnd = outcomeX - outcomeWidth - 22;
    const gateStep = gates.length > 1 ? (gateEnd - gateStart) / (gates.length - 1) : 0;
    const gateXs = Object.fromEntries(
      gates.map((gate, index) => [gate.id, Math.round(gateStart + index * gateStep)])
    );
    const rowStart = 56;
    const rowEnd = safeHeight - 30;
    const rowStep = count > 1 ? (rowEnd - rowStart) / (count - 1) : 0;
    const rowYs = Array.from({ length: count }, (_, index) =>
      Math.round(rowStart + index * rowStep)
    );
    return {
      width: safeWidth,
      height: safeHeight,
      labelX,
      labelLaneEnd,
      pathStartX,
      outcomeX,
      outcomeWidth,
      gateXs,
      rowYs,
    };
  }

  const publicApi = {
    boundaryEdgePath,
    deriveCheckRows,
    deriveBoundaryState,
    nodeMarker,
    renderBoundaryGraph,
    deriveSolverPaths,
    buildSolverLayout,
  };
  global.SolverVisuals = publicApi;
  if (typeof module !== "undefined" && module.exports) module.exports = publicApi;
})(typeof window !== "undefined" ? window : globalThis);
