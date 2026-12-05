import pytest

from egra_core.context import product_boundary, retrieve_cases


CURRENT_CASE = {
    "configuration": "C2", "task": "level walking", "side": "right",
    "product": {"model": "LLKJ-A", "liner_adjustable": True},
    "participant": {"prior_migration": True},
}
CURRENT_SEMANTICS = {
    "location": "medial knee contact", "sensation": "pressure",
    "activity": "right-limb weight-bearing", "factor": "strap pressure",
}


def confirmed(run_id, **overrides):
    return {
        "run_id": run_id, "case_id": f"CASE-{run_id}",
        "configuration": "C2", "task": "level walking", "side": "right",
        "product": {"model": "LLKJ-A", "liner_adjustable": True},
        "participant": {"prior_migration": True},
        "semantics": CURRENT_SEMANTICS.copy(),
        "requirements": [{"module": "strap", "direction": "decrease"}],
        "confirmation": {"decision": "confirm"}, **overrides,
    }


def test_retrieval_screens_for_confirmed_structurally_compatible_cases():
    incompatible = [
        confirmed("different-configuration", configuration="C1"),
        confirmed("different-product", product={"model": "OTHER"}),
        confirmed("other-region", semantics={**CURRENT_SEMANTICS, "location": "shin"}),
        confirmed("other-sensation", semantics={**CURRENT_SEMANTICS, "sensation": "numbness"}),
        confirmed("rejected", confirmation={"decision": "reject"}),
        confirmed("not-confirmed", confirmation=None),
        confirmed("declared", origin="declared_demo_reference"),
    ]
    alias = confirmed("pressure", semantics={
        **CURRENT_SEMANTICS, "location": "medial peripatellar region", "sensation": "focal pressure",
    })

    result = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, [*incompatible, alias])

    assert result["status"] == "matched"
    assert result["compatible_count"] == result["confirmed_count"] == 1
    assert result["best_match"]["id"] == "pressure"
    assert result["best_match"]["origin"] == "confirmed_memory"


def test_retrieval_ranks_reusable_cases_and_preserves_adaptation_differences():
    other_side = confirmed("z", task="stair descent", side="left", participant={"prior_migration": False})
    other_phase = confirmed("a", semantics={**CURRENT_SEMANTICS, "activity": "other phase"})
    result = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, [other_phase, other_side])

    assert [match["id"] for match in result["matches"]] == ["z", "a"]
    assert {item["field"]: (item["current"], item["historical"]) for item in result["differences"]} == {
        "task": ("level walking", "stair descent"),
        "side": ("right", "left"),
        "participant.prior_migration": (True, False),
    }


def test_retrieval_keeps_equal_score_order_stable():
    second = confirmed("b")
    first = confirmed("a")
    result = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, [second, first])

    assert [match["id"] for match in result["matches"]] == ["a", "b"]


def test_new_hard_limits_are_recorded_even_when_the_historical_case_had_no_limits():
    extra = {"allowed_directions": {"strap_preload": ["increase", "retain"]}}
    entry = {**CURRENT_CASE, "participant": {**CURRENT_CASE["participant"], **extra}}
    earlier = confirmed("unrestricted")
    result = retrieve_cases(entry, CURRENT_SEMANTICS, [earlier])
    assert result["differences"] == [{"field": "participant.allowed_directions",
                                       "historical": {}, "current": extra["allowed_directions"]}]


@pytest.mark.parametrize("extra", [
    {"allowed_directions": {"strap_preload": "decrease"}},
    {"preferred_directions": {"strap_preload": "unrecognized"}},
    {"allowed_directions": {"unknown_parameter": []}},
    {"allowed_directions": None},
])
def test_unsupported_individual_directions_require_review(extra):
    from egra_core.context import participant_design_issues, participant_design_prior

    prior = {**CURRENT_CASE["participant"], **extra}
    assert participant_design_issues(prior)
    assert participant_design_prior(prior) == CURRENT_CASE["participant"]


def test_retrieval_uses_measured_severity_and_individual_context():
    from egra_core.context import matching_semantics

    analysis = {"semantics": CURRENT_SEMANTICS.copy(), "physiology": {"severity": "moderate"}}
    legacy = {"analysis": analysis}
    measured = {**legacy, "evidence_contract": {"fields": {"severity": {"value": "moderate"}}}}
    current = matching_semantics(measured)
    assert current == matching_semantics(legacy)
    assert current["severity"] == "moderate" and "severity" not in analysis["semantics"]
    result = retrieve_cases(CURRENT_CASE, current, [
        confirmed("a-other-intensity", semantics={**current, "severity": "mild"}),
        confirmed("b-other-prior", semantics=current, participant={"prior_migration": False}),
        confirmed("z-same-prior", semantics=current),
    ])
    assert [row["id"] for row in result["matches"]] == ["z-same-prior", "b-other-prior", "a-other-intensity"]
    assert result["matches"][2]["differences"] == [
        {"field": "event.severity", "current": "moderate", "historical": "mild"}
    ]


def test_retrieval_prefers_matching_task_at_the_same_semantic_score():
    result = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, [
        confirmed("a", task="stair descent"), confirmed("z"),
    ])

    assert result["best_match"]["id"] == "z"


def test_reported_trigger_phase_changes_the_ranking_and_adaptation_context():
    current = {**CURRENT_SEMANTICS, "trigger_phase": "weight bearing"}
    matches = retrieve_cases(CURRENT_CASE, current, [
        confirmed("a-unknown"), confirmed("b-swing", semantics={**CURRENT_SEMANTICS, "trigger_phase": "swing"}),
        confirmed("z-stance", semantics=current.copy()),
    ])["matches"]

    assert [item["id"] for item in matches] == ["z-stance", "a-unknown", "b-swing"]
    assert [item["score"] for item in matches] == [1, 0.8, 0.8]
    assert matches[1]["differences"] == [{"field": "event.trigger_phase", "current": "weight bearing", "historical": None}]
    assert matches[2]["differences"] == [{"field": "event.trigger_phase", "current": "weight bearing", "historical": "swing"}]


def test_unreported_current_phase_cannot_be_inherited_from_the_history():
    stored = confirmed("phase", semantics={**CURRENT_SEMANTICS, "trigger_phase": "weight bearing"})
    match = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, [stored])["best_match"]

    assert match["score"] == 1
    assert match["differences"] == [{"field": "event.trigger_phase", "current": None, "historical": "weight bearing"}]


def test_retrieval_reuses_legacy_confirmed_record_with_known_configuration():
    legacy = confirmed("legacy")
    for field in ("task", "side", "product", "configuration"):
        del legacy[field]
    legacy["requirements"][0].update(configuration="C2", activity="level walking", side="left")

    result = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, [legacy])

    assert result["best_match"]["id"] == "legacy"
    assert {change["field"] for change in result["differences"]} == {"side"}


@pytest.mark.parametrize("memory", [
    [],
    [confirmed("unknown-config", configuration=None)],
    [confirmed("weak-overlap", semantics={
        **CURRENT_SEMANTICS, "activity": "other phase", "factor": "cushion position",
    })],
])
def test_retrieval_reports_unmatched_without_usable_confirmed_hit(memory):
    result = retrieve_cases(CURRENT_CASE, CURRENT_SEMANTICS, memory)

    assert result["status"] == "unmatched"
    assert result["matches"] == []
    assert result["best_match"] is None
    assert result["differences"] == []


def test_product_boundary_uses_current_model_configuration_and_side():
    result = product_boundary(CURRENT_CASE, CURRENT_SEMANTICS)

    assert result["configuration"] == "C2"
    assert result["product_model"] == "LLKJ-A"
    assert result["location"] == "medial knee contact"
    assert result["side"] == "right"
    assert result["modules"]["strap"]["directions"] == ["decrease", "retain", "increase"]
    assert result["modules"]["hinge"]["directions"] == ["retain"]
    assert result["modules"]["liner"]["adjustable"] is True
    assert any(item["id"] == "H_RETENTION_DEPENDENCY" for item in result["constraints"])


def test_product_boundary_fixed_liner_cannot_be_adjusted():
    case = {**CURRENT_CASE, "product": {"liner_adjustable": False}}
    result = product_boundary(case, CURRENT_SEMANTICS)

    assert result["modules"]["liner"]["installed"] is True
    assert result["modules"]["liner"]["directions"] == ["retain"]
    assert any(item["id"] == "H_FIXED_LINER" for item in result["constraints"])


def test_product_boundary_distinguishes_absent_parts_from_fixed_parts():
    product = {"liner_adjustable": True, "installed_modules": ["strap", "hinge"]}
    result = product_boundary({**CURRENT_CASE, "product": product}, CURRENT_SEMANTICS)

    assert result["modules"]["liner"]["installed"] is False
    assert result["modules"]["liner"]["directions"] == []
    assert result["modules"]["cushion"]["installed"] is False
    assert result["modules"]["strap"]["installed"] is True


@pytest.mark.parametrize(("case_fields", "event_fields"), [
    ({"side": None}, {}),
    ({}, {"reported_side": "ambiguous"}),
    ({}, {"reported_side": "left"}),
    ({}, {"location": "left medial knee"}),
    ({"product": {"model": "different device"}}, {}),
    ({"configuration": "C1"}, {}),
])
def test_contact_mapping_requires_a_supported_device_and_a_consistent_side(case_fields, event_fields):
    result = product_boundary({**CURRENT_CASE, **case_fields}, {**CURRENT_SEMANTICS, **event_fields})

    assert result["relevant_modules"] == []
    if "configuration" in case_fields or "product" in case_fields:
        assert not result["constraints"]
        assert not any(module["directions"] for module in result["modules"].values())


def test_consistent_explicit_laterality_resolves_installed_contact_parts():
    result = product_boundary(CURRENT_CASE, {**CURRENT_SEMANTICS, "location": "right medial knee",
                                            "reported_side": "right"})
    assert result["relevant_modules"] == ["strap", "cushion", "liner"]
