"""Run the manuscript's validation-driven analysis over synthetic evidence."""
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from typing import Callable, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from .agent_runtime import WORKFLOW, asset_hashes, run_skill
from .constraints import BraceConstraints
from .context import matching_semantics, product_boundary, retrieve_cases
from .evidence import build_event_package, empty_analysis, grounding_issues, supports_task_negative
from .evidence_contract import EvidenceContractError, build_evidence_contract
from .requirements import draft_issues, formulate, rebuild_draft
from .sensing import analyze_case
from .storage import Storage, utc_now


class RunState(TypedDict):
    run: dict


STAGES = {
    "ingest": "导入证据", "localize": "定位与信号分析", "ground": "结构化事件证据",
    "retrieve": "查询案例和产品边界", "formulate": "形成需求草案", "validate": "共享需求验证",
    "reconcile": "协调工程约束", "recover": "恢复证据处理", "persist": "准备持久化快照",
}
MAX_TRANSITIONS = WORKFLOW["limits"]["agent_steps"]
MAX_RECONCILIATIONS = WORKFLOW["limits"]["reconciliation_cycles"]
MAX_RECOVERIES = WORKFLOW["limits"]["recovery_cycles"]
AGENT_STAGES = {"formulate", "validate", "reconcile", "recover"}
RETRY_SENSING = "retry_sensing"


class Workflow:
    def __init__(self, data_root: Path, storage: Storage, sensing_fn: Callable | None = None, *, provider=None):
        self.data_root = Path(data_root)
        self.storage = storage
        self.sense = sensing_fn if sensing_fn is not None else self._sense_files
        self.provider = provider
        self.asset_hashes = asset_hashes()
        graph = StateGraph(RunState)
        for name, label in STAGES.items():
            graph.add_node(name, self._node(name, label))
        pipeline = WORKFLOW["pipeline"]
        graph.add_edge(START, pipeline[0])
        for start, end in zip(pipeline, pipeline[1:]):
            graph.add_edge(start, end)
        graph.add_conditional_edges(pipeline[-1], self._next_step, sorted(set(WORKFLOW["on_validation"].values())))
        for task, resume_at in WORKFLOW["resume_at"].items():
            graph.add_edge(task, resume_at)
        graph.add_edge("persist", END)
        self.graph = graph.compile()

    @staticmethod
    def _sense_files(snapshot, data_root):
        return analyze_case(snapshot, data_root, input_sha256=snapshot["input_sha256"])

    def run(self, case: dict):
        run = {
            "run_id": str(uuid4()), "case_id": case["case_id"], "created_at": utc_now(),
            "source_kind": case.get("source_kind"), "status": "RECOVER",
            "case": {**deepcopy(case), "input_sha256": {}},
            "analysis": empty_analysis(), "requirements": [], "candidates": [], "constraints": [],
            "stages": [], "retrieval": {}, "solver": {"status": "not_run", "model": None},
            "confirmation": None, "review_required": False, "recovery_reasons": [],
            "event_package": None, "evidence_contract": None, "context": {}, "formulation": {}, "drafts": [], "validation_steps": [],
            "reconciliation": None, "recovery_attempts": [], "validated_recovery_actions": [],
            "handoff": None,
            "execution": {
                "agent_steps": 0, "llm_calls": 0, "reconciliation_cycles": 0, "recovery_cycles": 0,
                "max_agent_steps": MAX_TRANSITIONS, "max_reconciliation_cycles": MAX_RECONCILIATIONS,
                "max_recovery_cycles": MAX_RECOVERIES,
                "max_llm_calls": WORKFLOW["limits"]["llm_calls"], "skill_calls": [],
                "provider": self.provider.name if self.provider else "offline",
                "model": self.provider.model if self.provider else None,
                "asset_sha256": self.asset_hashes.copy(),
            },
            "workflow_version": 5,
        }
        result = self.graph.invoke({"run": run}, config={"recursion_limit": 50})["run"]
        self.storage.save_run(result)
        return result

    def _node(self, name, label):
        handler = getattr(self, f"_{name}")

        def execute(state):
            run = state["run"]
            started = perf_counter()
            status, message = handler(run)
            if name in AGENT_STAGES and status != "skipped":
                run["execution"]["agent_steps"] += 1
            run["stages"].append({
                "name": name, "label": label, "status": status, "message": message,
                "elapsed_ms": round((perf_counter() - started) * 1000, 3),
            })
            return {"run": run}

        return execute

    def _ingest(self, run):
        if run["source_kind"] != "synthetic":
            run["recovery_reasons"].append("This demonstration expects declared synthetic evidence.")
            return "warning", run["recovery_reasons"][0]
        if not isinstance(run["case"].get("raw_text"), str):
            run["recovery_reasons"].append("The raw statement must be text.")
            return "warning", run["recovery_reasons"][0]
        return "completed", "Imported case metadata; evaluation ground truth remains outside inference."

    def _localize(self, run):
        if run["recovery_reasons"]:
            return "skipped", "Ingest found unavailable required inputs."
        try:
            run["analysis"] = self.sense(run["case"], self.data_root)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # Only explicitly transient I/O failures are safe to retry automatically.
            if isinstance(exc, (InterruptedError, BlockingIOError, TimeoutError)):
                run["recovery_failure"] = {"checkpoint": "localize", "category": "transient_io"}
            message = f"Evidence analysis failed: {type(exc).__name__}: {exc}"
            run["recovery_reasons"].append(message)
            run["analysis"]["reliability"]["reasons"] = [message]
            return "error", message
        boundary = run["analysis"]["boundary"]
        if boundary.get("status") == "no_event":
            if supports_task_negative(run["case"], boundary, run["analysis"]["semantics"], run["analysis"]["evidence"]):
                run["status"] = "NO_DISCOMFORT"
                return "completed", "The task baseline and current explicit denial support a task-level negative."
            reasons = run["analysis"]["reliability"].get("reasons") or ["No sufficiently supported localized event interval."]
            run["recovery_reasons"].extend(reasons)
            return "warning", "; ".join(reasons)
        return "completed", f"Computed evidence window {boundary['start']}–{boundary['end']} s."

    def _ground(self, run):
        if run["status"] == "NO_DISCOMFORT":
            return "skipped", "Task-level result does not produce an event evidence package."
        analysis = run["analysis"]
        if not run["recovery_reasons"]:
            package = build_event_package(run["case"], analysis)
            run["event_package"] = package
            run["recovery_reasons"].extend(grounding_issues(run["case"], package))
            try:
                run["evidence_contract"] = build_evidence_contract(run["case"], analysis, package)
                run["review_required"] = run["evidence_contract"]["reliability"]["review_required"]
            except EvidenceContractError as exc:
                if not run["recovery_reasons"]:
                    run["recovery_reasons"].append(str(exc))
        if run["recovery_reasons"]:
            run["review_required"] = True
            return "warning", "; ".join(run["recovery_reasons"])
        return "completed", "Bound normalized event fields to the current observations and task context."

    def _retrieve(self, run):
        if run["recovery_reasons"] or run["status"] == "NO_DISCOMFORT":
            return "skipped", "Case matching requires a grounded event."
        case, semantics = run["case"], matching_semantics(run)
        retrieval = retrieve_cases(case, semantics, self.storage.confirmed_memory())
        run["retrieval"] = retrieval
        run["context"] = {
            "participant_prior": case["participant"], "case_match": retrieval,
            "product_boundary": product_boundary(case, semantics),
        }
        return "completed", f"Case matching returned {retrieval['status']} after compatibility screening."

    def _formulate(self, run):
        if run["recovery_reasons"] or run["status"] == "NO_DISCOMFORT":
            return "skipped", "A draft requires a grounded discomfort event."
        requirements, formulation = formulate(run["case"], run["event_package"], run["retrieval"],
                                              boundary=run["context"]["product_boundary"])
        run["formulation"] = formulation
        if not requirements:
            reason = "No contact adjustment meets the current product boundary and participant restrictions."
            run["handoff_reason"] = "no_feasible_candidate"
            run["recovery_reasons"].append(reason)
            return "warning", reason
        if self.provider is not None:
            requirements = run_skill(self.provider, WORKFLOW["node_skills"]["formulate"], run, requirements)
            if not requirements:
                return ("error" if requirements is None else "warning"), run["recovery_reasons"][-1]
        run["candidates"] = [{
            "id": "CAND-DIRECT", "label": "Initial contact relief draft",
            "origin": "direct", "fit": None, "outcome": "proposed",
        }]
        self._record_draft(run, "initial", requirements)
        return "completed", f"Formulated {len(requirements)} initial requirements via the {formulation['route']} route."

    @staticmethod
    def _record_draft(run, kind, requirements):
        run["requirements"] = requirements
        run["drafts"].append({
            "version": len(run["drafts"]) + 1, "kind": kind, "requirements": deepcopy(requirements),
        })

    def _validate(self, run):
        if run["status"] == "NO_DISCOMFORT":
            return "skipped", "No event-level requirement to validate."
        if run["recovery_reasons"]:
            if run.get("handoff_reason"):
                return self._record_validation(run, "UNRESOLVED", "; ".join(run["recovery_reasons"]))
            if failure := run.get("recovery_failure"):
                actions = WORKFLOW["recovery_actions"].get(failure["checkpoint"], {}).get(failure["category"], ())
                allowed = [action for action in actions if action == RETRY_SENSING]
                if allowed:
                    known = self.storage.recovery_strategies()
                    learned = next((action for action in allowed if action in known), None)
                    run["recovery_plan"] = {**failure, "action": learned or allowed[0],
                                            "source": "workflow_memory" if learned else "built_in"}
            return self._record_validation(run, "RECOVER", "; ".join(run["recovery_reasons"]))
        if run.get("reconciliation_failed"):
            return self._record_validation(run, "UNRESOLVED", run["solver"]["message"])
        issues = draft_issues(run["requirements"], run["event_package"], run["analysis"]["evidence"])
        if issues:
            run["recovery_reasons"].extend(issues)
            return self._record_validation(run, "RECOVER", "; ".join(issues))
        status, solution = self._constraints(run).validate()
        run["solver"] = solution
        run["constraints"] = solution["trace"]
        if status == "VALID":
            for item in run["requirements"]:
                item["status"] = "validated"
            run["candidates"][-1]["outcome"] = "accepted"
            run["candidates"][-1]["fit"] = 1.0
            run["validated_recovery_actions"] = list(dict.fromkeys(
                attempt["action"] for attempt in run["recovery_attempts"]
            ))
        return self._record_validation(run, status, solution["message"])

    @staticmethod
    def _record_validation(run, status, reason):
        run["status"] = status
        next_action = {
            "VALID": "finalize", "RECONCILE": "reconcile", "UNRESOLVED": "expert_handoff",
            "RECOVER": run.get("recovery_plan", {}).get("action", "expert_handoff"),
        }[status]
        run["validation_steps"].append({
            "status": status, "draft_version": len(run["drafts"]) or None,
            "reason": reason, "next_action": next_action, "conflicts": run["solver"].get("unsat_core", []),
            "solver_status": run["solver"]["status"], "constraints": run["solver"].get("trace", []),
        })
        if status == "RECOVER" and "recovery_plan" in run:
            run["validation_steps"][-1]["recovery_plan"] = run["recovery_plan"].copy()
        return "completed" if status == "VALID" else "warning", reason

    @staticmethod
    def _constraints(run):
        return BraceConstraints(run["case"], run["context"]["product_boundary"], run["requirements"])

    def _next_step(self, state):
        run = state["run"]
        budget = run["execution"]
        target = WORKFLOW["on_validation"][run["status"]]
        reconcile = target == "reconcile"
        retry = target == "recover" and run.get("recovery_plan", {}).get("action") == RETRY_SENSING
        if not (reconcile or retry):
            return "persist"
        required_steps = 2 if reconcile else 3
        if budget["agent_steps"] + required_steps > MAX_TRANSITIONS:
            run["handoff_reason"] = "agent_budget_exhausted"
        elif reconcile:
            if budget["reconciliation_cycles"] < MAX_RECONCILIATIONS:
                return "reconcile"
            run["handoff_reason"] = "reconciliation_budget_exhausted"
        else:
            if budget["recovery_cycles"] < MAX_RECOVERIES:
                return "recover"
            run["handoff_reason"] = "recovery_budget_exhausted"
        return "persist"

    def _reconcile(self, run):
        run["execution"]["reconciliation_cycles"] += 1
        outcome = self._constraints(run).reconcile()
        run["reconciliation"] = outcome
        if outcome["status"] != "sat":
            run["reconciliation_failed"] = True
            run["solver"] = outcome
            run["constraints"] = outcome["trace"]
            return "warning", outcome["message"]
        draft = rebuild_draft(run["case"], run["event_package"], run["requirements"], outcome["model"])
        if self.provider is not None:
            draft = run_skill(self.provider, WORKFLOW["node_skills"]["reconcile"], run, draft)
            if draft is None:
                return "error", run["recovery_reasons"][-1]
        run["candidates"][-1]["outcome"] = "requires_reconciliation"
        run["candidates"].append({
            "id": "CAND-RECONCILED", "label": "Contact relief with liner retention compensation",
            "origin": "reconciled", "fit": None, "outcome": "proposed",
        })
        self._record_draft(run, "reconciled", draft)
        return "completed", "Reconstructed draft from the Z3 optimum; awaiting shared revalidation."

    def _recover(self, run):
        attempt = run.pop("recovery_plan")
        run.pop("recovery_failure")
        if run["case"]["input_sha256"]:
            attempt["input_sha256"] = run["case"]["input_sha256"]
        run["recovery_attempts"].append(attempt)
        run["case"]["input_sha256"] = {}
        run["execution"]["recovery_cycles"] += 1
        run["recovery_reasons"] = []
        return "completed", "Reopened the same synthetic inputs after a transient read interruption."

    @staticmethod
    def _persist(run):
        if run["status"] not in {"VALID", "NO_DISCOMFORT"}:
            if run["status"] == "RECONCILE":
                run["status"] = "UNRESOLVED"
            run["review_required"] = True
            run["validation_steps"][-1]["next_action"] = "expert_handoff"
            for item in run["requirements"]:
                item["status"] = "unresolved"
            for candidate in run["candidates"]:
                if candidate["outcome"] == "proposed":
                    proven_infeasible = run["solver"]["status"] == "unsat" and not run.get("handoff_reason")
                    candidate["outcome"] = "blocked" if proven_infeasible else "unresolved"
            run["handoff"] = {
                "reason_code": run.pop("handoff_reason", "automatic_resolution_unavailable"),
                "requirements": deepcopy(run["requirements"]),
                "event_package": run["event_package"],
                "evidence_contract": run["evidence_contract"],
                "reasons": run["recovery_reasons"] or [run["validation_steps"][-1]["reason"]],
                "conflicts": run["solver"].get("unsat_core", []),
                "conflict_sources": [deepcopy(row) for row in run["constraints"]
                                     if row["id"] in run["solver"].get("unsat_core", ())],
            }
        run.pop("recovery_failure", None)
        run.pop("recovery_plan", None)
        run.pop("reconciliation_failed", None)
        return "completed", "Prepared complete run with decision trace for one atomic SQLite commit."

