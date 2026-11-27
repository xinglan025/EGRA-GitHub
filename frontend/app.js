(function (global) {
  "use strict";

  function shouldStartComplete(search) {
    const params = new URLSearchParams(String(search || "").toLowerCase());
    return params.get("state") === "complete";
  }

  function visiblePointCount(total, progress) {
    if (!Number.isFinite(total) || total <= 0) return 0;
    const normalized = Math.max(0, Math.min(1, Number(progress) || 0));
    return Math.min(total, Math.ceil(total * normalized));
  }

  function buildTimeTicks(start, end) {
    const first = Number(start);
    const last = Number(end);
    const middle = Number((first + (last - first) / 2).toFixed(10));
    return [first, middle, last].map((value, index) => ({
      value,
      label: `${value.toFixed(1)}${index === 2 ? " s" : ""}`,
    }));
  }

  function computeChartLayout(width, height) {
    const safeWidth = Math.max(260, Math.round(Number(width) || 0));
    const safeHeight = Math.max(140, Math.round(Number(height) || 0));
    const margin = { top: 12, right: 14, bottom: 34, left: 48 };
    return {
      width: safeWidth,
      height: safeHeight,
      margin,
      plotLeft: margin.left,
      plotRight: safeWidth - margin.right,
      plotTop: margin.top,
      plotBottom: safeHeight - margin.bottom,
      plotWidth: safeWidth - margin.left - margin.right,
      plotHeight: safeHeight - margin.top - margin.bottom,
    };
  }

  const CONTEXT_IDS = ["profile", "memory", "boundary"];
  const CANDIDATE_OUTCOMES = ["selected", "alternative", "blocked"];

  function queryValue(search, key) {
    return new URLSearchParams(String(search || "")).get(key);
  }

  function normalizeContext(search) {
    const value = queryValue(search, "context");
    return CONTEXT_IDS.includes(value) ? value : "boundary";
  }

  function normalizeCandidate(search) {
    const value = queryValue(search, "candidate");
    return CANDIDATE_OUTCOMES.includes(value) ? value : "selected";
  }

  function deriveViewModel(source) {
    const model = source || {};
    const event = model.event || {};
    const suppliedContexts = Array.isArray(model.contextModules) ? model.contextModules : [];
    const fallbackContexts = {
      profile: "Participant Prior",
      memory: "Case Match",
      boundary: "Product Boundary",
    };
    const contextModules = CONTEXT_IDS.map((id) => {
      const module = suppliedContexts.find((item) => item?.id === id);
      return module
        ? {
            id,
            label: module.label,
            status: module.status,
            details: Array.isArray(module.details) ? [...module.details] : [],
            available: true,
          }
        : {
            id,
            label: fallbackContexts[id],
            status: "Not loaded",
            details: [],
            available: false,
          };
    });
    const graphAvailable = Boolean(model.productGraph?.nodes?.length && model.productGraph?.edges?.length);
    const candidates = (Array.isArray(model.candidates) ? model.candidates : []).map((candidate) => ({
      ...candidate,
      gates: {
        ...(candidate.gates || {}),
        ...(graphAvailable ? {} : { boundary: "unavailable" }),
      },
    }));
    const selectedCandidate = graphAvailable
      ? candidates.find((candidate) => candidate.outcome === "selected")
      : null;
    const requirement = model.validatedRequirement || {};
    return {
      session: { id: model.session?.id || "Unavailable", task: model.session?.task || "Recorded movement" },
      event: {
        window: event.window || "Event window unavailable",
        summary: event.summary || "Event summary unavailable",
        semantics: ["location", "activity", "sensation", "severity"].map((id) => ({
          id,
          label: event[id] || "Not loaded",
        })),
        reliability: Array.isArray(event.reliability) ? event.reliability.map((item) => ({ ...item })) : [],
      },
      contextModules,
      productGraph: graphAvailable ? model.productGraph : null,
      constraintGates: Array.isArray(model.constraintGates) ? model.constraintGates : [],
      candidates,
      requirements: graphAvailable ? (model.requirements || []).filter(r => candidates.some(c =>
        c.id === r.id && c.outcome === 'selected' && model.constraintGates?.length &&
        model.constraintGates.every(g => ['pass','support'].includes(c.gates[g.id])))) : [],
      boundaryState: graphAvailable ? null : "Boundary graph unavailable",
      requirementState: selectedCandidate && requirement.module ? "Valid" : "No valid requirement",
      requirement: {
        path: [requirement.module, requirement.parameter, requirement.direction].filter(Boolean),
        goal: requirement.goal || "No valid requirement",
        preservation: requirement.preservation || "Not available",
        evidence: Array.isArray(requirement.evidenceIds) ? requirement.evidenceIds.join(" + ") : "Not available",
        trace: requirement.trace || "Not available",
        details: Array.isArray(requirement.details) ? [...requirement.details] : [],
      },
    };
  }

  function partPresentation(id, valid) {
    const targets = {
      strap: {group:'strap',pin:'01',status:'01 Strap · Preload ↓'},
      cushion: {group:'cushion',pin:'02',status:'02 Cushion pad · Contact area ↑'},
      liner: {group:null,pin:null,status:'03 Anti-slip liner · No mapped mesh'},
    };
    if (!valid) return {group:null,pin:null,status:'No valid requirement'};
    return targets[id] || {group:null,pin:null,status:'No adjustment target'};
  }

  function applyPartHighlight(groups, presentation) {
    for (const [part, objects] of Object.entries(groups)) {
      objects.forEach(object => {
        const material = object.material;
        object.userData.baseDisplayColor ??= material.color.clone();
        material.color.copy(object.userData.baseDisplayColor);
        const selected = part === presentation.group;
        if (selected) material.color.set('#b73730');
        material.emissive.set(selected ? '#691e18' : '#000000');
        material.emissiveIntensity = selected ? 0.18 : 0;
      });
    }
  }

  const publicApi = {
    partPresentation,
    applyPartHighlight,
    shouldStartComplete,
    visiblePointCount,
    buildTimeTicks,
    computeChartLayout,
    normalizeContext,
    normalizeCandidate,
    deriveViewModel,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = publicApi;
  if (typeof document === "undefined") return;

  const page = document.getElementById("case-workbench");
  const trigger = document.getElementById("analysis-trigger");
  const triggerLabel = trigger?.querySelector(".button-label");
  const analysisStatus = document.getElementById("analysis-status");
  const caseState = document.querySelector("#case-state b");
  const progress = document.getElementById("phase-progress");
  const phaseNodes = Array.from(document.querySelectorAll("[data-phase-node]"));
  const reveals = Array.from(document.querySelectorAll(".phase-reveal"));
  const canvas = document.getElementById("semg-chart");
  let data = null;
  let caseModel = {};
  let viewModel = deriveViewModel(caseModel);
  const traceTrigger = document.querySelector(".trace-trigger");
  const traceDetails = document.getElementById("trace-details");
  const sessionTrigger = document.getElementById("session-switcher");
  const sessionDetails = document.getElementById("session-details");

  function hydrateSemanticModel() {
    document.getElementById("session-id").textContent = `Case ${viewModel.session.id}`;
    document.getElementById("session-task").textContent = viewModel.session.task;
    document.querySelector('.text-item blockquote').textContent = `“${viewModel.event.summary}”`;
    document.querySelector('.text-item blockquote').title = 'Raw synthetic case statement · T1';
    document.querySelector('.signal-lock strong').textContent = viewModel.event.window;
    document.querySelectorAll("[data-event-semantic]").forEach((element) => {
      const semantic = viewModel.event.semantics.find((item) => item.id === element.dataset.eventSemantic);
      element.querySelector("span").textContent = semantic?.label || "Not loaded";
    });
    document.querySelectorAll("[data-reliability]").forEach((element) => {
      const reliability = viewModel.event.reliability[Number(element.dataset.reliability)];
      element.querySelector("span").textContent = reliability?.label || "Not loaded";
    });
    viewModel.contextModules.forEach((module) => {
      const control = document.querySelector(`[data-context="${module.id}"]`);
      control.querySelector("strong").textContent = module.label;
      control.querySelector("small").textContent = module.status;
      control.disabled = !module.available;
      control.setAttribute("aria-disabled", String(!module.available));
    });
    hydrateContextDetails();
    hydrateRequirement();
  }

  function hydrateRequirement() {
    const requirement = viewModel.requirement;
    const valid = viewModel.requirementState === "Valid";
    document.getElementById("requirement-module").textContent = requirement.path[0] || "No valid requirement";
    document.getElementById("requirement-parameter").textContent = requirement.path[1] || "";
    document.getElementById("requirement-direction").textContent = requirement.path[2] || "";
    document.getElementById("requirement-goal").textContent = requirement.goal;
    document.getElementById("requirement-preservation").textContent = requirement.preservation;
    document.getElementById("requirement-evidence").textContent = requirement.evidence;
    document.getElementById("requirement-trace").textContent = valid ? `Trace ${requirement.trace}` : requirement.trace;
    document.querySelector(".requirement-path").setAttribute("aria-label", requirement.path.join(", ") || viewModel.requirementState);
    document.getElementById("requirement-state").lastChild.textContent = valid ? "VALID" : caseModel.actualStatus || "READY";
    page.dataset.requirementState = valid ? "valid" : "unavailable";
    document.getElementById("trace-detail-0").textContent = requirement.details[0] || viewModel.requirementState;
    document.getElementById("trace-detail-1").textContent = requirement.details[1] || "";
    const cards = document.getElementById('final-requirements');
    cards.replaceChildren();
    viewModel.requirements.forEach(item => {
      const card = document.createElement('article'); card.className = 'final-requirement'; card.dataset.requirement = item.id;
      const heading = document.createElement('h3');
      const number = document.createElement('span'); number.className = 'requirement-number'; number.textContent = item.number;
      const name = document.createElement('span'); name.textContent = item.module;
      heading.append(number,name);
      const adjustment = document.createElement('div'); adjustment.className = 'final-adjustment';
      adjustment.textContent = `${item.parameter} ${item.direction === 'Decrease' ? '↓' : '↑'}`;
      const goal = document.createElement('p'); goal.textContent = item.goal;
      const actual = global.EGRA_CURRENT_RUN?.requirements?.find(r => r.id === item.backendId);
      if (actual) card.title = `${actual.target} · ${actual.module} · ${actual.parameter} · ${actual.direction}\n${actual.reason}\nEvidence: ${actual.evidence_ids.join(' + ')}\n${actual.rule_id} · ${actual.origin}`;
      card.append(heading,adjustment,goal); cards.append(card);
    });
  }

  const reducedMotion = global.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;

  let currentPhase = 0;
  let chartProgress = 0;
  let running = false;
  let timers = [];
  let animationFrame = 0;
  let activeContext = normalizeContext(global.location.search);
  let activeOutcome = normalizeCandidate(global.location.search);

  function renderSolverVisuals() {
    const candidate = viewModel.candidates.find((item) => item.outcome === activeOutcome);
    const graph = document.getElementById("boundary-graph");
    const unavailable = document.getElementById("boundary-unavailable");
    if (viewModel.productGraph) {
      graph.hidden = false;
      unavailable.hidden = true;
      document.getElementById("graph-state").textContent = "Selected path";
      const graphState = global.SolverVisuals.deriveBoundaryState(viewModel.productGraph, viewModel.requirementState === 'Valid' ? candidate?.id || 'strap' : 'none');
      global.SolverVisuals.renderBoundaryGraph(graph, graphState);
    } else {
      graph.hidden = true;
      unavailable.hidden = false;
      unavailable.textContent = viewModel.boundaryState;
      document.getElementById("graph-state").textContent = viewModel.boundaryState;
    }
    const paths = global.SolverVisuals.deriveSolverPaths(
      viewModel.candidates,
      viewModel.constraintGates
    );
    global.SolverVisuals.renderSolverFlow(
      document.getElementById("solver-flow"),
      paths,
      viewModel.constraintGates,
      activeOutcome
    );
  }

  function replaceQueryState(key, value) {
    const url = new URL(global.location.href);
    url.searchParams.set(key, value);
    global.history.replaceState({}, "", url);
  }

  function selectContext(id, updateUrl = true) {
    const context = viewModel.contextModules.find((item) => item.id === id);
    activeContext = context?.available ? id : "boundary";
    document.querySelectorAll(".context-control").forEach((button) => {
      const selected = button.dataset.context === activeContext;
      button.classList.toggle("is-active", selected);
      button.setAttribute("aria-expanded", String(selected));
      button.setAttribute('role','tab');
      button.setAttribute('aria-selected',String(selected));
      button.tabIndex=selected?0:-1;
    });
    document.querySelectorAll("[data-context-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.contextPanel !== activeContext;
      panel.setAttribute('role','tabpanel');
    });
    if (updateUrl) replaceQueryState("context", activeContext);
  }

  function selectCandidate(outcome, updateUrl = true) {
    activeOutcome = CANDIDATE_OUTCOMES.includes(outcome) ? outcome : "selected";
    page.dataset.activeCandidate = activeOutcome;
    document.querySelectorAll("[data-candidate]").forEach((button) => {
      const pressed = button.dataset.candidate === activeOutcome;
      button.setAttribute("aria-pressed", String(pressed));
      button.classList.toggle("is-active", pressed);
    });
    if (updateUrl) replaceQueryState("candidate", activeOutcome);
    renderSolverVisuals();
  }

  function setSolverStep(step) {
    page.dataset.solverStep = step;
    const label =
      step === "selection" && viewModel.requirementState !== "Valid"
        ? "UNAVAILABLE"
        : step === "reconcile"
        ? "RECONCILING"
        : step === "selection"
          ? "RECONCILED"
          : step.toUpperCase();
    document.getElementById("solver-state").textContent = label;
    document.getElementById("reconcile-state").textContent = label;
  }

  function hydrateContextDetails() {
    viewModel.contextModules.forEach((module) => {
      if (module.id === "boundary") return;
      const panel = document.querySelector(`[data-context-panel="${module.id}"]`);
      panel.replaceChildren();
      const heading = document.createElement("h4");
      heading.textContent = module.label;
      if (module.available) {
        const list = document.createElement("ul");
        module.details.forEach((detail) => {
          const item = document.createElement("li");
          item.textContent = detail;
          list.append(item);
        });
        panel.append(heading, list);
      } else {
        const status = document.createElement("p");
        status.textContent = module.status;
        panel.append(heading, status);
      }
    });
  }

  function chartGeometry() {
    const rect = canvas.getBoundingClientRect();
    const layout = computeChartLayout(
      rect.width || canvas.parentElement.clientWidth || 720,
      rect.height || canvas.parentElement.clientHeight || 260
    );
    const { width, height } = layout;
    const ratio = Math.min(global.devicePixelRatio || 1, 2);
    const scaledWidth = Math.round(width * ratio);
    const scaledHeight = Math.round(height * ratio);
    if (canvas.width !== scaledWidth || canvas.height !== scaledHeight) {
      canvas.width = scaledWidth;
      canvas.height = scaledHeight;
    }
    const context = canvas.getContext("2d");
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    return { context, ...layout };
  }

  function drawSemgChart(value) {
    chartProgress = Math.max(0, Math.min(1, Number(value) || 0));
    if (!canvas) return;
    const {
      context: ctx,
      width,
      height,
      margin,
      plotLeft,
      plotRight,
      plotTop,
      plotBottom,
      plotWidth,
      plotHeight,
    } = chartGeometry();
    const times = data?.series?.time || [];
    const signal = data?.series?.signal || [];
    const rms = data?.series?.rms || [];

    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#f8fafb";
    ctx.fillRect(0, 0, width, height);
    if (!times.length || times.length !== signal.length || times.length !== rms.length) {
      ctx.fillStyle = "#62717a";
      ctx.font = "16px Inter, Segoe UI, sans-serif";
      ctx.fillText("sEMG series unavailable", margin.left, height / 2);
      return;
    }

    const xMin = times[0];
    const xMax = times[times.length - 1];
    const allValues = signal.concat(rms);
    let yMin = Math.min(...allValues, 0);
    let yMax = Math.max(...allValues, 0.001);
    const yPad = Math.max(0.001, (yMax - yMin) * 0.12);
    yMin -= yPad;
    yMax += yPad;
    const x = (sample) => plotLeft + ((sample - xMin) / Math.max(0.001, xMax - xMin)) * plotWidth;
    const y = (sample) => plotBottom - ((sample - yMin) / Math.max(0.001, yMax - yMin)) * plotHeight;

    ctx.strokeStyle = "#dfe6e9";
    ctx.fillStyle = "#68777f";
    ctx.lineWidth = 1;
    ctx.font = "16px Inter, Segoe UI, sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let tick = 0; tick <= 3; tick += 1) {
      const py = plotTop + (plotHeight * tick) / 3;
      const label = yMax - ((yMax - yMin) * tick) / 3;
      ctx.beginPath();
      ctx.moveTo(plotLeft, py);
      ctx.lineTo(plotRight, py);
      ctx.stroke();
      ctx.fillText(label.toFixed(2), plotLeft - 8, py);
    }

    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    buildTimeTicks(xMin, xMax).forEach(({ value, label }) => {
      const px = x(value);
      ctx.beginPath();
      ctx.moveTo(px, plotTop);
      ctx.lineTo(px, plotBottom);
      ctx.stroke();
      ctx.fillText(label, px, plotBottom + 8);
    });

    if (currentPhase >= 1 && data?.peakWindow) {
      const start = Math.max(plotLeft, x(data.peakWindow.start));
      const end = Math.min(plotRight, x(data.peakWindow.end));
      ctx.fillStyle = "rgba(15, 123, 115, 0.10)";
      ctx.fillRect(start, plotTop, Math.max(2, end - start), plotHeight);
      ctx.strokeStyle = "rgba(15, 123, 115, 0.55)";
      ctx.setLineDash([5, 5]);
      ctx.strokeRect(start, plotTop, Math.max(2, end - start), plotHeight);
      ctx.setLineDash([]);
    }

    const count = visiblePointCount(times.length, chartProgress);
    function strokeSeries(series, color, lineWidth, opacity) {
      if (count < 2) return;
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.globalAlpha = opacity;
      ctx.lineWidth = lineWidth;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      for (let index = 0; index < count; index += 1) {
        const px = x(times[index]);
        const py = y(series[index]);
        if (index === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    strokeSeries(signal, "#7795a3", 1.1, 0.72);
    strokeSeries(rms, "#0f7b73", 2.4, 1);
    ctx.strokeStyle = "#bfcbd0";
    ctx.strokeRect(plotLeft, plotTop, plotWidth, plotHeight);
  }

  function animateChart(target) {
    cancelAnimationFrame(animationFrame);
    const startValue = chartProgress;
    const duration = reducedMotion ? 80 : 900;
    const startedAt = performance.now();
    function frame(now) {
      const elapsed = Math.min(1, (now - startedAt) / duration);
      const eased = 1 - Math.pow(1 - elapsed, 3);
      drawSemgChart(startValue + (target - startValue) * eased);
      if (elapsed < 1) animationFrame = requestAnimationFrame(frame);
    }
    animationFrame = requestAnimationFrame(frame);
  }

  function updatePhaseRail(phase) {
    const completion = phase <= 0 ? 0 : ((phase - 1) / 3) * 100;
    if (progress) progress.style.width = `${completion}%`;
    phaseNodes.forEach((node) => {
      const index = Number(node.dataset.phaseNode);
      node.classList.toggle("is-complete", index < phase || phase === 4);
      node.classList.toggle("is-current", index === phase && phase < 4);
    });
  }

  function revealPhase(phase) {
    reveals.forEach((element) => {
      const revealAt = Number(element.dataset.phase || 99);
      element.classList.toggle("is-visible", revealAt <= phase);
    });
  }

  function setPhase(phase, status) {
    currentPhase = phase;
    page.dataset.phase = String(phase);
    if (status) analysisStatus.textContent = status;
    updatePhaseRail(phase);
    revealPhase(phase);
    if (phase === 1) animateChart(0.48);
    if (phase === 2) animateChart(1);
    if (phase === 4) completeAnalysis(status);
  }

  function completeAnalysis(status) {
    timers.forEach((timer) => clearTimeout(timer));
    timers = [];
    running = false;
    currentPhase = 4;
    page.dataset.phase = "4";
    page.classList.remove("state-ready", "state-running");
    page.classList.add("state-complete");
    revealPhase(4);
    updatePhaseRail(4);
    drawSemgChart(1);
    selectContext(normalizeContext(global.location.search), false);
    selectCandidate(normalizeCandidate(global.location.search), false);
    setSolverStep("selection");
    const valid = viewModel.requirementState === "Valid";
    if (caseState) caseState.textContent = valid ? "VALID" : caseModel.actualStatus || "READY";
    if (analysisStatus) analysisStatus.textContent = status || (valid ? "Requirement valid" : "No valid requirement");
    if (trigger) trigger.disabled = false;
    if (triggerLabel) triggerLabel.textContent = "Run Analysis";
  }

  function resetAnalysis() {
    timers.forEach((timer) => clearTimeout(timer));
    timers = [];
    cancelAnimationFrame(animationFrame);
    running = false;
    currentPhase = 0;
    page.dataset.phase = "0";
    page.dataset.solverStep = "";
    page.classList.remove("state-running", "state-complete");
    page.classList.add("state-ready");
    revealPhase(0);
    updatePhaseRail(0);
    drawSemgChart(0.16);
    if (caseState) caseState.textContent = "READY";
    if (analysisStatus) analysisStatus.textContent = "Synthetic inputs loaded · ready to analyze";
    document.getElementById("solver-state").textContent = "READY";
    document.getElementById("reconcile-state").textContent = "READY";
    if (trigger) trigger.disabled = false;
    if (triggerLabel) triggerLabel.textContent = "Run Analysis";
  }

  function setRun(run, selectedCase) {
    global.EGRA_CURRENT_RUN = run;
    const adapted = global.RunAdapter.adaptRun(run,selectedCase);
    caseModel = adapted.model; data = adapted.data;
    global.EGRA_CASE_MODEL = caseModel;
    viewModel = deriveViewModel(caseModel);
    hydrateSemanticModel();
    selectContext(activeContext,false);
    selectCandidate(activeOutcome,false);
    global.MechanismPaths?.render(caseModel);
    if (run) {
      completeAnalysis(`${run.status} · saved result · ${run.stages?.reduce((sum,stage)=>sum+(stage.elapsed_ms || 0),0).toFixed(1)} ms`);
      const reconciled = run.requirements?.some(item => item.origin === 'reconciled');
      const solverStatus = adapted.valid && reconciled ? 'RECONCILED' : run.status;
      document.getElementById('solver-state').textContent = solverStatus;
      document.getElementById('reconcile-state').textContent = solverStatus;
      // The rail summarizes stored stage results after the synchronous request.
      const names = ['localize','ground','formulate','validate'];
      phaseNodes.forEach((node,index)=>{
        const stage = run.stages?.findLast(item=>item.name===names[index]);
        node.classList.toggle('is-complete',stage?.status==='completed');
        node.classList.remove('is-current');
        node.title=stage ? `${stage.name} · ${stage.status} · ${stage.elapsed_ms} ms\n${stage.message}` : 'Stage not returned';
      });
    } else resetAnalysis();
    canvas?.setAttribute('aria-label',run?.analysis?.chart ? `${run.analysis.chart.channel}: actual synthetic signal, ${run.analysis.chart.times.length} display points; measured window ${viewModel.event.window}` : 'Signal appears after analysis');
    return adapted;
  }

  function setPending(pending, message) {
    running = pending;
    trigger.disabled = pending;
    triggerLabel.textContent = pending ? 'Analysis in progress…' : 'Run Analysis';
    if (pending) {
      page.classList.remove('state-ready','state-complete'); page.classList.add('state-running');
      page.dataset.requirementState='unavailable';
      caseState.textContent='PENDING'; analysisStatus.textContent=message || 'Waiting for the offline workflow response';
      updatePhaseRail(0);
    } else page.classList.remove('state-running');
  }
  traceTrigger.addEventListener("click", () => {
    const expanded = traceTrigger.getAttribute("aria-expanded") === "true";
    traceTrigger.setAttribute("aria-expanded", String(!expanded));
    traceDetails.hidden = expanded;
  });
  sessionTrigger.addEventListener("click", () => {
    const expanded = sessionTrigger.getAttribute("aria-expanded") === "true";
    sessionTrigger.setAttribute("aria-expanded", String(!expanded));
    sessionDetails.hidden = expanded;
  });
  document.querySelectorAll(".context-control").forEach((button) => {
    button.addEventListener("click", () => selectContext(button.dataset.context));
    button.addEventListener('keydown',event=>{
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const index=CONTEXT_IDS.indexOf(button.dataset.context);
      const next=event.key==='Home'?0:event.key==='End'?2:(index+(event.key==='ArrowRight'?1:2))%3;
      selectContext(CONTEXT_IDS[next]);
      document.querySelector(`[data-context="${CONTEXT_IDS[next]}"]`).focus();
    });
  });
  document.querySelectorAll("[data-candidate]").forEach((button) => {
    button.addEventListener("click", () => selectCandidate(button.dataset.candidate));
  });
  global.addEventListener("resize", () => drawSemgChart(chartProgress));
  hydrateSemanticModel();
  hydrateContextDetails();
  selectContext(activeContext, false);
  selectCandidate(activeOutcome, false);
  resetAnalysis();

  global.CaseAnalysis = {
    ...publicApi,
    resetAnalysis,
    setRun,
    setPending,
    setPhase,
    drawSemgChart,
    selectContext,
    selectCandidate,
    setSolverStep,
    renderSolverVisuals,
  };
})(typeof window !== "undefined" ? window : globalThis);
