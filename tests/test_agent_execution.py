"""Integration boundaries for the evidence contract and the two agent skills."""
from copy import deepcopy

import pytest

from test_workflow import case, observation

from egra_core.requirements import is_confirmable_snapshot
from egra_core.agent_provider import ProviderRequestError
from egra_core.storage import Storage
from egra_core.workflow import Workflow


def test_offline_execution_writes_a_verified_contract_without_model_calls(tmp_path):
    flow = Workflow(tmp_path, Storage(tmp_path / "cases.db"), sensing_fn=lambda *_: observation())
    run = flow.run(case())
    assert run["evidence_contract"]["fields"]["trigger_phase"]["value"] is None
    assert run["execution"]["provider"] == "offline"
    assert run["execution"]["skill_calls"] == []
    assert run["execution"]["llm_calls"] == 0
    assert is_confirmable_snapshot(run)
    altered = deepcopy(run)
    altered["evidence_contract"]["raw_text"] = ""
    assert not is_confirmable_snapshot(altered)


def test_invalid_model_decisions_are_bounded_and_cannot_enter_memory(tmp_path):
    class InvalidReply:
        name, model = "fixture", "invalid-output-test"

        def complete(self, messages):
            return {"requirements": ["unexpected format"]}

    store = Storage(tmp_path / "cases.db")
    flow = Workflow(tmp_path, store, sensing_fn=lambda *_: observation(), provider=InvalidReply())
    run = flow.run(case())
    assert run["status"] == "UNRESOLVED"
    assert run["requirements"] == [] and run["drafts"] == []
    calls = run["execution"]["skill_calls"]
    assert [call["outcome"] for call in calls] == ["invalid_output"] * 3
    assert run["execution"]["llm_calls"] == len(calls)
    assert run["execution"]["recovery_cycles"] == 2
    assert run["handoff"]["reason_code"] == "invalid_skill_output"
    assert store.get_run(run["run_id"]) == run
    assert not is_confirmable_snapshot(run)


def test_incomplete_request_preserves_its_receipt_for_handoff(tmp_path):
    class InterruptedProvider:
        name, model = "fixture", "interrupted-request-test"

        def complete(self, messages):
            raise ProviderRequestError("Model turn interrupted.", {"thread_id": "interrupted-turn"})

    store = Storage(tmp_path / "runs.db")
    run = Workflow(tmp_path, store, sensing_fn=lambda *_: observation(), provider=InterruptedProvider()).run(case())
    assert run["status"] == "UNRESOLVED" and not is_confirmable_snapshot(run)
    call, = store.get_run(run["run_id"])["execution"]["skill_calls"]
    assert call["outcome"] == "provider_error"
    assert call["receipt"]["thread_id"] == "interrupted-turn"


def test_supported_abstention_hands_off_without_requesting_a_positive_answer(tmp_path):
    from fastapi.testclient import TestClient
    from egra_core.main import create_app
    from test_agent_trace import GroundedProvider

    with TestClient(create_app(tmp_path / "inputs", tmp_path / "abstain.db")) as client:
        store = client.app.state.storage
        provider = GroundedProvider(excluded={"REQ-STRAP", "REQ-CUSHION"})
        workflow = Workflow(tmp_path, store, sensing_fn=lambda *_: observation(), provider=provider)
        run = workflow.run(case())
        assert run["status"] == "UNRESOLVED" and run["handoff"]["reason_code"] == "no_supported_candidate"
        assert provider.calls == run["execution"]["llm_calls"] == 1
        assert run["execution"]["recovery_cycles"] == 0
        assert not run["requirements"] and not run["drafts"] and run["solver"]["status"] == "not_run"
        call, = store.get_run(run["run_id"])["execution"]["skill_calls"]
        assert call["outcome"] == "no_supported_candidate" and call["receipt"]["response_id"] == "1"
        assert all(row["disposition"] == "exclude" and row["reason"] for row in call["response"]["decisions"])
        assert all(row["action"] == "candidate_excluded" for row in run["formulation"]["adaptation"])
        assert next(s for s in run["stages"] if s["name"] == "formulate")["status"] == "warning"
        assert client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm"}).status_code == 409
        assert store.confirmed_memory() == []


@pytest.mark.parametrize("defect", ["unbound_citation", "retained_excluded_action"])
def test_abstention_still_validates_evidence_and_matched_history(tmp_path, defect):
    from test_agent_trace import GroundedProvider

    class CorrectingProvider(GroundedProvider):
        def complete(self, messages):
            reply = super().complete(messages)
            if self.calls == 1:
                if defect == "unbound_citation":
                    reply["decisions"][0]["evidence_ids"] = ["UNKNOWN"]
                else:
                    old = reply["history"][0]
                    old.update(disposition="retained", candidate_id=old["requirement_id"])
            return reply

    store = Storage(tmp_path / "abstain.db")
    old = Workflow(tmp_path, store, sensing_fn=lambda *_: observation()).run(case())
    store.confirm(old["run_id"], "confirm")
    provider = CorrectingProvider(excluded={"REQ-STRAP", "REQ-CUSHION"})
    run = Workflow(tmp_path, store, sensing_fn=lambda *_: observation(), provider=provider).run(case())
    assert run["execution"]["recovery_cycles"] == 1
    assert [row["outcome"] for row in run["execution"]["skill_calls"]] == ["invalid_output", "no_supported_candidate"]
    assert run["status"] == "UNRESOLVED" and run["handoff"]["reason_code"] == "no_supported_candidate"


def test_report_distinguishes_direct_evidence_from_action_added_in_reconciliation(tmp_path):
    from egra_core.report import run_report
    from test_agent_trace import GroundedProvider

    run = Workflow(tmp_path, Storage(tmp_path / "runs.db"), sensing_fn=lambda *_: observation(),
                   provider=GroundedProvider(excluded={"REQ-CUSHION"})).run(case())
    table = run_report(run, tmp_path).partition("<h2>Requirements</h2>")[2].partition("</table>")[0]
    liner_row = next(row for row in table.split("</tr>") if "liner_retention" in row)
    assert "<td>reconciled</td>" in liner_row and "<td>added</td>" in liner_row
    assert "D4_RETENTION_COMPENSATION" in liner_row


def test_reconciliation_receives_the_draft_and_rejects_a_vacuously_satisfied_liner_rule(tmp_path):
    import json
    from test_agent_trace import GroundedProvider

    class InspectingProvider(GroundedProvider):
        def complete(self, messages):
            data = json.loads(messages[1]["content"])
            reply = super().complete(messages)
            if "solver" in data:
                self.solver = data["solver"]
                if self.calls == 2:
                    next(row for row in reply["decisions"] if row["candidate_id"] == "REQ-LINER")[
                        "constraint_ids"] = ["H_FIXED_LINER"]
            return reply

    provider = InspectingProvider()
    run = Workflow(tmp_path, Storage(tmp_path / "runs.db"), sensing_fn=lambda *_: observation(),
                   provider=provider).run(case())
    assert run["status"] == "VALID"
    assert [call["outcome"] for call in run["execution"]["skill_calls"]] == ["accepted", "invalid_output", "accepted"]
    applicable = provider.solver["action_constraints"]
    trace = {row["id"]: row for row in provider.solver["constraints"]}
    assert trace["E_MIGRATION"]["context_refs"] == ["/context/participant_prior/prior_migration"]
    assert trace["D1_CONTACT_RELIEF"]["evidence_ids"]
    assert "D4_RETENTION_COMPENSATION" in applicable["REQ-LINER"]
    assert {"H_FIXED_LINER", "D5_NO_UNNEEDED_CHANGE"}.isdisjoint(applicable["REQ-LINER"])
    assert "D4_RETENTION_COMPENSATION" not in applicable["REQ-STRAP"]
    for source, projected in zip(run["drafts"][0]["requirements"], provider.solver["previous_draft"]):
        assert projected["reason"] == source["reason"] and projected["uncertainty"] == source["uncertainty"]


def test_formulation_receives_the_product_rules_used_by_the_solver(tmp_path):
    import json
    from test_agent_trace import GroundedProvider

    class InspectProvider(GroundedProvider):
        def complete(self, messages):
            payload = json.loads(messages[1]["content"])
            if "solver" not in payload:
                self.rules = payload["product_boundary"].get("design_rules", {})
            return super().complete(messages)

    provider = InspectProvider()
    run = Workflow(tmp_path, Storage(tmp_path / "runs.db"), sensing_fn=lambda *_: observation(),
                   provider=provider).run(case())
    labels = {row["id"]: row["label"] for row in run["constraints"]}
    assert provider.rules == {key: labels[key] for key in ("D1_CONTACT_RELIEF", "D2_CONTACT_AREA")}
