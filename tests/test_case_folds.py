import csv
from pathlib import Path
import subprocess
import sys

import pytest

from egra_core.case_folds import split_case_bank


@pytest.fixture
def manifests():
    participants = []
    records = []
    for fold in range(1, 6):
        train = []
        test = []
        for number in range(40):
            subject = f"test-subject-{number}"
            relative_group = (number // 8 - (fold - 1)) % 5
            if relative_group == 0:
                split = "test"
                test.append(subject)
            elif relative_group == 1:
                split = "validation"
            else:
                split = "train"
                train.append(subject)
            participants.append({"fold": str(fold), "subject_id": subject, "split": split})

        for index, subject in enumerate(train):
            # Each fold chooses four events. All 24 reserved events may come from six people.
            for event in (0, 1, 2, 3 + fold % 2):
                records.append({"fold": str(fold), "subject_id": subject, "case_id": f"{subject}-{event}",
                                "role": "verification" if index < 6 else "memory"})

        # Six through ten queries per fold, drawn from four held-out people per fold.
        for query in range(5 + fold):
            subject = test[query % 4]
            records.append({"fold": str(fold), "subject_id": subject,
                            "case_id": f"{subject}-{query // 4}", "role": "query"})
    return records, participants


def test_explicit_memberships_preserve_input_records_and_order(manifests):
    records, participants = manifests
    folds = split_case_bank(reversed(records), reversed(participants))
    assert set(folds) == set(range(1, 6))
    for number, fold in folds.items():
        members = [row for row in reversed(records) if row["fold"] == str(number)]
        assert fold.memory == [row for row in members if row["role"] == "memory"]
        assert fold.verification == [row for row in members if row["role"] == "verification"]
        assert fold.queries == [row for row in members if row["role"] == "query"]
        assert (len(fold.memory), len(fold.verification), len(fold.queries)) == (72, 24, 5 + number)
        assert len({row["subject_id"] for row in fold.memory}) == 18
    assert sum(len(fold.queries) for fold in folds.values()) == 40


@pytest.mark.parametrize("record_role,invalid_split", [
    ("verification", "validation"), ("memory", "test"), ("query", "train"), ("query", "validation"),
])
def test_only_eligible_participants_supply_each_kind_of_event(manifests, record_role, invalid_split):
    records, participants = manifests
    target = next(row for row in records if row["role"] == record_role)
    other = next(row for row in participants if row["fold"] == target["fold"] and row["split"] == invalid_split)
    target.update(subject_id=other["subject_id"], case_id="misassigned-event")
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


@pytest.mark.parametrize("role", ["memory", "verification", "query"])
def test_rejects_duplicate_events_within_a_fold(manifests, role):
    records, participants = manifests
    first, second = [row for row in records if row["role"] == role][:2]
    second.update(case_id=first["case_id"], subject_id=first["subject_id"])
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


def test_case_id_cannot_change_owner_across_folds(manifests):
    records, participants = manifests
    first_query = next(row for row in records if row["role"] == "query")
    # This person's events are absent from fold five, where they belong to validation.
    records[-1]["case_id"] = first_query["case_id"]
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


@pytest.mark.parametrize("removed", ["verification", "query"])
def test_rejects_incomplete_event_assignments(manifests, removed):
    records, participants = manifests
    records.remove(next(row for row in records if row["role"] == removed))
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


def test_checks_each_training_participant_contributes_four(manifests):
    records, participants = manifests
    first, fifth = records[0], records[4]
    first.update(subject_id=fifth["subject_id"], case_id="extra-event")
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


def test_requires_24_reserved_events_as_well_as_96_candidates(manifests):
    records, participants = manifests
    records[0]["role"] = "memory"
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


def test_validates_participant_split_sizes_and_memberships(manifests):
    records, participants = manifests
    unused = next(row for row in participants if row["split"] == "validation")
    for invalid in (participants + [dict(unused)], [row for row in participants if row is not unused]):
        with pytest.raises(ValueError):
            split_case_bank(records, invalid)


def test_each_participant_is_held_out_in_one_fold(manifests):
    records, participants = manifests
    # Swap a validation member and a held-out member who supplied no queries.
    queried = {row["subject_id"] for row in records if row["fold"] == "1" and row["role"] == "query"}
    held_out = next(row for row in participants if row["fold"] == "1" and row["split"] == "test"
                    and row["subject_id"] not in queried)
    validation = next(row for row in participants if row["fold"] == "1" and row["split"] == "validation")
    held_out["split"], validation["split"] = "validation", "test"
    with pytest.raises(ValueError):
        split_case_bank(records, participants)


@pytest.mark.parametrize("table,field,value", [
    (0, "fold", "6"), (0, "subject_id", " missing "), (0, "case_id", " event"),
    (0, "role", "unassigned"), (1, "fold", "0"), (1, "split", "verification"),
])
def test_rejects_invalid_values(manifests, table, field, value):
    manifests[table][0][field] = value
    with pytest.raises(ValueError):
        split_case_bank(*manifests)


@pytest.mark.parametrize("table,field", [(0, "fold"), (0, "role"), (1, "subject_id"), (1, "split")])
def test_requires_explicit_membership_fields(manifests, table, field):
    del manifests[table][0][field]
    with pytest.raises(ValueError):
        split_case_bank(*manifests)


def test_owner_test_fold_alone_cannot_define_training_roles(manifests):
    _, participants = manifests
    legacy = [{"case_id": "event", "subject_id": "subject", "owner_test_fold": 1}]
    with pytest.raises(ValueError):
        split_case_bank(legacy, participants)


def test_cli_reports_only_aggregate_counts_from_private_manifests(manifests, tmp_path):
    records, participants = manifests
    record_path = tmp_path / "records.csv"
    participant_path = tmp_path / "participants.csv"
    for path, rows in ((record_path, records), (participant_path, participants)):
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    script = Path(__file__).resolve().parents[1] / "backend/egra_core/case_folds.py"
    result = subprocess.run([sys.executable, script, record_path, "--participants", participant_path],
                            check=True, text=True, capture_output=True)
    assert result.stdout.splitlines() == [
        "fold,memory_records,memory_participants,query_records,query_participants,candidate_records,verification_records",
        *(f"{number},72,18,{5 + number},4,96,24" for number in range(1, 6)),
    ]
    assert not result.stderr


@pytest.mark.parametrize("contents", [
    "fold,subject_id,subject_id,case_id,role\n",
    "fold,subject_id,case_id\n",
    "fold,subject_id,case_id,role\n1,private-id,private-event,unknown\n",
    "fold,subject_id,case_id,role\n1,private-id,private-event,query,private-note\n",
])
def test_cli_rejects_invalid_records_without_echoing_ids_or_partial_counts(manifests, tmp_path, contents):
    _, participants = manifests
    roster_path = tmp_path / "participants.csv"
    with roster_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["fold", "subject_id", "split"])
        writer.writeheader()
        writer.writerows(participants)
    events_path = tmp_path / "records.csv"
    events_path.write_text(contents, encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "backend/egra_core/case_folds.py"
    result = subprocess.run([sys.executable, script, events_path, "--participants", roster_path],
                            text=True, capture_output=True)
    assert result.returncode != 0
    assert not result.stdout
    assert "Cannot partition case bank" in result.stderr
    assert "private-" not in result.stderr
