"""Archive admission binds each accepted model decision to a real workflow draft."""
from copy import deepcopy
import json

import pytest

from egra_core.agent_provider import Completion
from egra_core.requirements import is_confirmable_snapshot, snapshot_status
from egra_core.storage import Storage
from egra_core.workflow import Workflow
from test_workflow import case, observation


class GroundedProvider:
    name, model = "fixture", "decision-fixture"

    def __init__(self, retries=0, excluded=()):
        self.retries = retries
        self.calls = 0
        self.excluded = set(excluded)

    def complete(self, messages):
        self.calls += 1
        receipt = {"channel": self.name, "requested_model": self.model, "response_id": str(self.calls)}
        if self.calls <= self.retries:
            return Completion({"invalid": True}, receipt)
        data = json.loads(messages[1]["content"])
        event = data["event"]
        bindings = {**event["fields"], **event["context"]}
        solver = data.get("solver")
        previous = {item["id"] for item in solver["previous_draft"]} if solver else set()
        decisions = []
        for item in data["candidates"]:
            refs = [ref for name in item["evidence_fields"] for ref in bindings[name]["evidence_ids"]]
            decision = {"candidate_id": item["id"], "reason": "Current evidence supports " + item["parameter"],
                        "uncertainty": event["reliability"]["reasons"], "evidence_ids": list(dict.fromkeys(refs))}
            if solver:
                decision.update(change="preserved" if item["id"] in previous else "added",
                                constraint_ids=[item["rule_id"]])
            else:
                decision["disposition"] = "exclude" if item["id"] in self.excluded else "select"
            decisions.append(decision)
        chosen = {item["candidate_id"] for item in decisions if item.get("disposition") == "select"}
        history = [{"requirement_id": old["id"], "disposition": "retained" if old["id"] in chosen else "excluded",
                    "candidate_id": old["id"] if old["id"] in chosen else None,
                    "reason": "Checked the recorded action against the current candidate list."}
                   for old in data["case_match"]["requirements"]]
        reply = ({"skill": "reconciliation", "source_draft_version": solver["source_draft_version"]}
                 if solver else {"skill": "formulation", "history": history})
        return Completion({**reply, "decisions": decisions}, receipt)


def execute(directory, provider, migration=True):
    store = Storage(directory / "archive.db")
    flow = Workflow(directory, store, sensing_fn=lambda *_: observation(), provider=provider)
    run = flow.run(case(migration=migration))
    assert run["status"] == "VALID", run["recovery_reasons"]
    return store, run


@pytest.mark.parametrize("migration,retries,requests", [(False, 0, 1), (True, 0, 2), (True, 2, 4)])
def test_model_workflow_can_confirm_and_retrieve_accepted_decisions(tmp_path, migration, retries, requests):
    provider = GroundedProvider(retries)
    store, run = execute(tmp_path, provider, migration)
    assert run["execution"]["llm_calls"] == requests == provider.calls
    assert is_confirmable_snapshot(store.get_run(run["run_id"]))
    store.confirm(run["run_id"], "confirm")
    assert store.confirmed_memory()[0]["requirements"] == run["requirements"]


def test_selected_subset_and_confirmed_history_keep_their_model_provenance(tmp_path):
    store, first = execute(tmp_path, GroundedProvider(excluded=["REQ-STRAP"]))
    assert [r["id"] for r in first["drafts"][0]["requirements"]] == ["REQ-CUSHION"]
    assert [r["id"] for r in first["requirements"]] == ["REQ-CUSHION"]
    assert first["reconciliation"] is None
    assert first["solver"]["model"] == {"strap_preload": 0, "cushion_contact_area": 1, "liner_retention": 0}
    evidence = next(row for row in first["constraints"] if row["id"] == "E_CONTACT")
    assert evidence["evidence_ids"] == first["requirements"][0]["evidence_ids"]
    store.confirm(first["run_id"], "confirm")
    _, second = execute(tmp_path, GroundedProvider())
    assert second["retrieval"]["best_match"]["run_id"] == first["run_id"]
    sources = {r["id"]: r.get("adapted_from") for r in second["drafts"][0]["requirements"]}
    assert sources["REQ-CUSHION"]["run_id"] == first["run_id"]
    assert sources["REQ-STRAP"] is None
    assert is_confirmable_snapshot(second)


def test_prompt_revision_keeps_grounded_archives_readable(model_run):
    archived = deepcopy(model_run)
    archived["execution"]["asset_sha256"]["agent.md"] = "a" * 64
    archived["execution"]["skill_calls"][1]["request_sha256"] = "b" * 64
    assert is_confirmable_snapshot(archived)
    archived["execution"]["skill_calls"][1]["response"]["decisions"][0]["evidence_ids"].append("unobserved")
    assert not is_confirmable_snapshot(archived)


@pytest.mark.parametrize("version", [None, 1, 2])
def test_model_archive_cannot_bypass_trace_checks_by_downgrading_version(model_run, version):
    run = deepcopy(model_run)
    if version is None:
        run.pop("workflow_version")
    else:
        run["workflow_version"] = version
    run["execution"]["skill_calls"][-1]["response"] = {}
    assert not is_confirmable_snapshot(run)


@pytest.fixture(scope="module")
def model_run(tmp_path_factory):
    return execute(tmp_path_factory.mktemp("trace"), GroundedProvider(1))[1]


@pytest.mark.parametrize("damage", [
    "missing_calls", "counter", "version", "sequence", "digest", "zero_digest", "receipt", "wrong_model",
    "lost_acceptance", "invented_evidence", "altered_initial_draft", "altered_final_draft",
    "bad_constraint", "history", "missing_stage", "wrong_conflict_step", "wrong_optimum", "offline_claim",
    "reordered_soft_goals", "false_optimization_status", "inactive_rule_called_active", "incorrect_next_action",
    "step_count", "reconcile_count", "exceeded_configured_calls", "ground_error", "removed_evidence_status",
])
def test_inconsistent_model_archive_cannot_enter_memory(model_run, damage):
    run = deepcopy(model_run)
    execution = run["execution"]
    calls = execution["skill_calls"]
    initial, final = (r for r in calls if r["outcome"] == "accepted")
    if damage == "missing_calls": execution["skill_calls"] = []
    if damage == "counter": execution["llm_calls"] += 1
    if damage == "version": final["source_draft_version"] = 0
    if damage == "sequence": calls[-1]["number"] = 1
    if damage == "digest": initial["request_sha256"] = "invalid"
    if damage == "zero_digest": initial["request_sha256"] = "0" * 64
    if damage == "receipt": initial["receipt"] = {}
    if damage == "wrong_model": final["receipt"]["requested_model"] = "other-model"
    if damage == "lost_acceptance": final["outcome"] = "invalid_output"
    if damage == "invented_evidence": initial["response"]["decisions"][0]["evidence_ids"].append("FAKE")
    if damage == "altered_initial_draft": run["drafts"][0]["requirements"][0]["reason"] = "Unattributed prose."
    if damage == "altered_final_draft":
        run["drafts"][-1]["requirements"][0]["reason"] = run["requirements"][0]["reason"] = "Unattributed prose."
    if damage == "bad_constraint": final["response"]["decisions"][0]["constraint_ids"] = ["FALSE"]
    if damage == "history": run["formulation"]["adaptation"] = []
    if damage == "missing_stage": run["stages"] = [s for s in run["stages"] if s["name"] != "reconcile"]
    if damage == "wrong_conflict_step": run["validation_steps"][0]["status"] = "VALID"
    if damage == "incorrect_next_action": run["validation_steps"][0]["next_action"] = "finalize"
    if damage == "wrong_optimum": run["reconciliation"]["model"]["liner_retention"] = 0
    if damage == "reordered_soft_goals": run["reconciliation"]["objective"]["priorities"].reverse()
    if damage == "false_optimization_status": run["reconciliation"]["objective"]["priorities"][-1]["satisfied"] = True
    if damage == "inactive_rule_called_active":
        next(row for row in run["reconciliation"]["trace"] if row["id"] == "H_FIXED_LINER")["active"] = True
    if damage == "offline_claim": execution.update(provider="offline", model=None, llm_calls=0, skill_calls=[])
    if damage == "step_count": execution["agent_steps"] = 0
    if damage == "reconcile_count": execution["reconciliation_cycles"] = 0
    if damage == "exceeded_configured_calls": execution["max_llm_calls"] = 1
    if damage == "ground_error": next(s for s in run["stages"] if s["name"] == "ground")["status"] = "error"
    if damage == "removed_evidence_status": run["stages"][-1]["status"] = "skipped"
    assert snapshot_status(run) == "UNVERIFIED"
    assert not is_confirmable_snapshot(run)


def test_offline_and_prior_snapshot_formats_keep_their_own_admission_rules(tmp_path):
    _, run = execute(tmp_path, None)
    assert is_confirmable_snapshot(run)
    for version in (1, 2):
        old = deepcopy(run)
        old["workflow_version"] = version
        old.pop("evidence_contract")
        old.pop("execution")
        assert is_confirmable_snapshot(old)
    run["requirements"][0]["reason"] = run["drafts"][-1]["requirements"][0]["reason"] = "Unattributed prose."
    assert not is_confirmable_snapshot(run)
