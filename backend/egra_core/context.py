"""Case and product context for the synthetic requirement-analysis workflow."""

from unicodedata import normalize


SEMANTIC_FIELDS = ("location", "sensation", "activity", "factor")
OPTIONAL_MATCH_FIELDS = ("trigger_phase", "severity")
DIRECTIONS = {-1: "decrease", 0: "retain", 1: "increase"}
MODULE_PARAMETERS = {"strap": "strap_preload", "cushion": "cushion_contact_area",
                     "liner": "liner_retention", "hinge": "hinge_rom"}
ADJUSTABLE_PARAMETERS = {value for module, value in MODULE_PARAMETERS.items() if module != "hinge"}
PRIOR_DIRECTION_FIELDS = ("allowed_directions", "preferred_directions")
MATCH_THRESHOLD = 0.75
UNKNOWN_TERMS = {"", "unknown", "unavailable", "undetermined"}
LOCATION_ALIASES = {
    "medial knee contact", "medial knee", "medial peripatellar region",
    "medial patellar region", "inner knee", "膝内侧", "髌骨内侧",
}
SENSATION_ALIASES = {"pressure", "focal pressure", "localized pressure", "压迫", "局部压迫"}


def _term(value):
    if not isinstance(value, str):
        return ""
    term = " ".join(normalize("NFKC", value).casefold().replace("-", " ").replace("_", " ").split())
    return "" if term in UNKNOWN_TERMS else term


def _semantic_term(field, value):
    term = _term(value)
    if field == "location":
        for side in ("right ", "left "):
            term = term.removeprefix(side)
        if term in LOCATION_ALIASES:
            return "medial knee contact"
    if field == "sensation" and term in SENSATION_ALIASES:
        return "pressure"
    return term


def matching_semantics(run):
    """Combine text semantics with the same measured severity for memory and query records."""
    analysis = run["analysis"]
    fields = (run.get("evidence_contract") or {}).get("fields", {})
    severity = fields["severity"]["value"] if "severity" in fields else analysis["physiology"]["severity"]
    return {**analysis["semantics"], "severity": severity}


def participant_design_issues(prior):
    """Validate the optional engineering declarations before they become skill or solver inputs."""
    issues = []
    for field in PRIOR_DIRECTION_FIELDS:
        if field not in prior:
            continue
        mapping = prior[field]
        if not isinstance(mapping, dict) or not mapping.keys() <= ADJUSTABLE_PARAMETERS:
            issues.append(f"participant.{field} requires a mapping for supported adjustable parameters.")
            continue
        for parameter, value in mapping.items():
            if field == "allowed_directions":
                valid = (isinstance(value, list) and all(item in DIRECTIONS.values() for item in value)
                         and len(value) == len(set(value)))
            else:
                valid = value in DIRECTIONS.values()
            if not valid:
                issues.append(f"Invalid direction declaration for participant.{field}.{parameter}.")
    return issues


def participant_design_prior(prior):
    """Expose only the typed engineering facts associated with this event."""
    result = {}
    if type(prior.get("prior_migration")) is bool:
        result["prior_migration"] = prior["prior_migration"]
    for field in PRIOR_DIRECTION_FIELDS:
        if field in prior and not participant_design_issues({field: prior[field]}):
            if field == "allowed_directions":
                result[field] = {parameter: sorted(directions) for parameter, directions in prior[field].items()}
            else:
                result[field] = dict(prior[field])
    return result


def _requirement_fact(requirements, field):
    terms = {}
    for requirement in requirements or ():
        value = requirement.get(field) if isinstance(requirement, dict) else None
        if key := _term(value):
            terms[key] = value
    if len(terms) == 1:
        return next(iter(terms.values()))
    return None


def _case_facts(entry):
    case = entry.get("case") or {}
    requirements = entry.get("requirement_records") or entry.get("requirements")
    product = entry.get("product") or case.get("product") or {}
    return {
        "configuration": entry.get("configuration") or case.get("configuration")
        or _requirement_fact(requirements, "configuration"),
        "task": entry.get("task") or case.get("task") or _requirement_fact(requirements, "activity"),
        "side": entry.get("side") or case.get("side") or _requirement_fact(requirements, "side"),
        "participant": entry.get("participant") or case.get("participant") or {},
        "product": product,
        "product_model": entry.get("product_model") or case.get("product_model")
        or product.get("model") or product.get("product_model"),
    }


def _differences(current, historical, semantics, historical_semantics):
    differences = []
    for field in (*SEMANTIC_FIELDS, *OPTIONAL_MATCH_FIELDS):
        value = semantics.get(field)
        stored = historical_semantics.get(field)
        current_term = _semantic_term(field, value)
        stored_term = _semantic_term(field, stored)
        if current_term != stored_term and (field in OPTIONAL_MATCH_FIELDS or (current_term and stored_term)):
            differences.append({"field": f"event.{field}", "current": value, "historical": stored})
    for field in ("task", "side"):
        value, stored = current.get(field), historical.get(field)
        current_term, stored_term = _term(value), _term(stored)
        if current_term and stored_term and current_term != stored_term:
            differences.append({"field": field, "current": value, "historical": stored})
    for group in ("participant", "product"):
        common = current[group].keys() & historical[group].keys()
        common -= {"id", "model", "product_model", *PRIOR_DIRECTION_FIELDS}
        for field in sorted(common):
            value, stored = current[group][field], historical[group][field]
            if value is not None and stored is not None and value != stored:
                differences.append({"field": f"{group}.{field}", "current": value, "historical": stored})
    current_prior = participant_design_prior(current["participant"])
    stored_prior = participant_design_prior(historical["participant"])
    for field in PRIOR_DIRECTION_FIELDS:
        if current_prior.get(field, {}) != stored_prior.get(field, {}):
            differences.append({"field": f"participant.{field}", "current": current_prior.get(field, {}),
                                "historical": stored_prior.get(field, {})})
    return differences


def retrieve_cases(case: dict, semantics: dict, memory: list[dict]) -> dict:
    """Screen confirmed case memory before deterministic demo ranking."""
    facts = _case_facts(case)
    configuration, model = _term(facts["configuration"]), _term(facts["product_model"])
    task = _term(facts["task"])
    fields = (*SEMANTIC_FIELDS, *(field for field in OPTIONAL_MATCH_FIELDS if _term(semantics.get(field))))
    event = {field: _semantic_term(field, semantics.get(field)) for field in fields}
    compatible = []
    for entry in memory:
        confirmation = entry.get("confirmation") or {}
        if (not entry.get("run_id") or confirmation.get("decision") != "confirm"
                or entry.get("origin") not in (None, "confirmed_memory")
                or entry.get("status", "VALID") != "VALID"):
            continue
        historical = _case_facts(entry)
        if not configuration or configuration != _term(historical["configuration"]):
            continue
        stored_model = _term(historical["product_model"])
        if model and stored_model and model != stored_model:
            continue
        stored_semantics = entry.get("semantics") or {}
        stored_event = {field: _semantic_term(field, stored_semantics.get(field)) for field in fields}
        if any(not event[field] or event[field] != stored_event[field] for field in ("location", "sensation")):
            continue
        score = sum(bool(event[field]) and event[field] == stored_event[field] for field in fields) / len(fields)
        same_task = bool(task) and task == _term(historical["task"])
        identifier = entry["run_id"]
        match = {**entry, "id": identifier, "origin": "confirmed_memory",
                 "label": f"Confirmed synthetic case {entry.get('case_id') or identifier}",
                 "score": score, "fit": score,
                 "differences": _differences(facts, historical, semantics, stored_semantics)}
        migration = facts["participant"].get("prior_migration")
        same_prior = type(migration) is bool and historical["participant"].get("prior_migration") is migration
        compatible.append((match, same_task, same_prior))

    compatible.sort(key=lambda value: (-value[0]["score"], not value[1], not value[2], value[0]["id"]))
    matches = [match for match, _, _ in compatible if match["score"] >= MATCH_THRESHOLD]
    best = matches[0] if matches else None
    return {"status": "matched" if best else "unmatched", "matches": matches[:3],
            "confirmed_count": len(matches), "compatible_count": len(compatible),
            "best_match": best, "differences": best["differences"] if best else [],
            "threshold": MATCH_THRESHOLD, "reference_declared": False,
            "method": "Structural screen; controlled event overlap; ties resolved by task, migration prior and record ID",
            "memory_policy": "Only explicitly confirmed VALID runs; rejected records are excluded"}


def product_boundary(case: dict, semantics: dict) -> dict:
    """Resolve the declared module and direction domains for the current demo case."""
    facts = _case_facts(case)
    product = facts["product"]
    models = (facts["product_model"], product.get("model"), product.get("product_model"))
    supported = facts["configuration"] == "C2" and all(model in (None, "LLKJ-A") for model in models)
    installed_modules = product.get("installed_modules")
    installed = set(MODULE_PARAMETERS) if supported else set()
    if installed_modules is not None:
        installed = {_term(module) for module in installed_modules}
    modules = {}
    for module, parameter in MODULE_PARAMETERS.items():
        present = module in installed
        adjustable = supported and present and (module in ("strap", "cushion")
                                                or (module == "liner" and product.get("liner_adjustable") is True))
        directions = list(DIRECTIONS.values()) if adjustable else ["retain"] if present and supported else []
        modules[module] = {"parameter": parameter, "installed": present,
                           "adjustable": adjustable, "directions": directions}

    raw_location = semantics.get("location")
    location = _semantic_term("location", raw_location) or None
    side = _term(facts["side"])
    location_prefix = _term(raw_location).partition(" ")[0]
    side_consistent = (side in ("left", "right") and semantics.get("reported_side") in (None, side)
                       and (location_prefix not in ("left", "right") or location_prefix == side))
    relevant = []
    if supported and side_consistent and location == "medial knee contact":
        relevant = [module for module in ("strap", "cushion", "liner") if module in installed]
    constraints = [{"id": "H_RETENTION_DEPENDENCY", "kind": "hard", "source": "declared_demo_rule",
                    "description": "With prior brace migration, reduced strap preload requires increased liner retention."}]
    if not modules["liner"]["adjustable"]:
        constraints.append({"id": "H_FIXED_LINER", "kind": "hard", "source": "case_product",
                            "description": "A fixed, absent, or undeclared liner cannot be adjusted."})
    if modules["hinge"]["installed"]:
        constraints.append({"id": "H_FIXED_HINGE_ROM", "kind": "hard", "source": "declared_demo_rule",
                            "description": "Preserve hinge range of motion in this demonstration."})
    return {"product_model": facts["product_model"], "configuration": facts["configuration"],
            "location": location, "side": facts["side"], "modules": modules,
            "relevant_modules": relevant, "constraints": constraints if supported else [],
            "source": "declared_synthetic_product_boundary" if supported else "unsupported_product_boundary"}
