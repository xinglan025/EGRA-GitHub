"""Run one language skill against a frozen event and retain a per-call receipt."""
from hashlib import sha256
import json
from pathlib import Path

from .agent_provider import ProviderError, ProviderOutputError
from .agent_skills import NoSupportedCandidate, apply_skill, formulation_adaptation, prepare_skill, skill_messages


ASSETS = Path(__file__).with_name("agent_assets")
WORKFLOW = json.loads((ASSETS / "workflow.json").read_text(encoding="utf-8"))


def asset_hashes():
    return {path.name: sha256(path.read_bytes()).hexdigest()
            for path in sorted(ASSETS.iterdir()) if path.suffix in (".md", ".json")}


def skill_request(messages, correction=None):
    if not correction:
        return list(messages)
    return [*messages, {"role": "user", "content": "Return a corrected response for the same input. " + correction}]


def request_sha256(messages):
    return sha256(json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def run_skill(provider, skill, run, candidates):
    """A format correction uses the same checkpoint and counts toward both budgets."""
    execution = run["execution"]
    try:
        payload = prepare_skill(skill, run, run["evidence_contract"], candidates)
        messages = skill_messages(skill, payload)
    except ValueError as exc:
        run["handoff_reason"] = "invalid_skill_input"
        run["recovery_reasons"].append(str(exc))
        return None
    revision = len(run["drafts"])
    correction = None
    while execution["llm_calls"] < execution["max_llm_calls"]:
        request = skill_request(messages, correction)
        if correction:
            execution["recovery_cycles"] += 1
        execution["llm_calls"] += 1
        trace = {"number": execution["llm_calls"], "skill": skill, "source_draft_version": revision,
                 "request_sha256": request_sha256(request)}
        execution["skill_calls"].append(trace)
        try:
            reply = provider.complete(request)
            trace["receipt"] = getattr(reply, "receipt", {})
            trace["response"] = dict(reply)
            selected = apply_skill(skill, payload, reply, candidates)
            if not selected:
                raise ValueError("No supported requirement selected for this draft.")
            if skill == "formulation":
                run["formulation"]["adaptation"] = formulation_adaptation(reply)
            trace["outcome"] = "accepted"
            return selected
        except NoSupportedCandidate as exc:
            trace["outcome"] = run["handoff_reason"] = "no_supported_candidate"
            run["formulation"]["adaptation"] = formulation_adaptation(reply)
            run["recovery_reasons"].append(str(exc))
            return []
        except (ProviderOutputError, ValueError) as exc:
            correction = str(exc)[:600] or "The response does not satisfy the skill contract."
            trace.update(outcome="invalid_output", error=correction)
            if getattr(exc, "receipt", None):
                trace["receipt"] = exc.receipt
            if execution["recovery_cycles"] >= execution["max_recovery_cycles"]:
                run["handoff_reason"] = "invalid_skill_output"
                run["recovery_reasons"].append(correction)
                return None
        except ProviderError as exc:
            trace.update(outcome="provider_error", error=str(exc))
            if exc.receipt:
                trace["receipt"] = exc.receipt
            run["handoff_reason"] = "model_request_failed"
            run["recovery_reasons"].append(str(exc))
            return None
    run["handoff_reason"] = "llm_budget_exhausted"
    run["recovery_reasons"].append("Model call budget exhausted at the current skill checkpoint.")
    return None
