import csv
from pathlib import Path
import subprocess
import sys

import pytest

from egra_core.case_folds import split_case_bank


@pytest.fixture
def rows():
    return [
        {"case_id": f"{subject}-{event}", "subject_id": str(subject), "owner_test_fold": str(subject % 5 + 1)}
        for subject in range(40) for event in range(4)
    ]


def test_folds_partition_records_by_participant(rows):
    folds = split_case_bank(reversed(rows))
    assert set(folds) == set(range(1, 6))
    for number, fold in folds.items():
        expected_queries = [row for row in reversed(rows) if row["owner_test_fold"] == str(number)]
        expected_memory = [row for row in reversed(rows) if row["owner_test_fold"] != str(number)]
        assert fold.queries == expected_queries and len(fold.queries) == 32
        assert fold.memory == expected_memory and len(fold.memory) == 128
        assert {row["subject_id"] for row in fold.queries}.isdisjoint(row["subject_id"] for row in fold.memory)


@pytest.mark.parametrize("wrong_value", ["0", "1"])
def test_checks_each_supplied_membership_against_the_owner_fold(rows, wrong_value):
    for row in rows:
        for k in range(1, 6):
            row[f"in_fold_{k}"] = str(int(row["owner_test_fold"] != str(k)))
    assert len(split_case_bank(rows)[1].memory) == 128
    k = 1 if wrong_value == "1" else 2
    rows[0][f"in_fold_{k}"] = wrong_value
    with pytest.raises(ValueError, match=f"in_fold_{k}"):
        split_case_bank(rows)


@pytest.mark.parametrize(("edit", "error"), [
    (lambda rows: rows[0].update(owner_test_fold="2"), "participant"),
    (lambda rows: rows[0].update(case_id=rows[-1]["case_id"]), "case_id"),
    (lambda rows: rows[0].update(owner_test_fold="6"), "owner_test_fold"),
    (lambda rows: rows.pop(), "four records"),
    (lambda rows: rows.__delitem__(slice(0, 4)), "eight participants"),
])
def test_rejects_invalid_member_lists(rows, edit, error):
    edit(rows)
    with pytest.raises(ValueError, match=error):
        split_case_bank(rows)


def test_rejects_whitespace_aliases_across_participant_folds(rows):
    for row in rows:
        if row["subject_id"] == "1":
            row["subject_id"] = " 0"
    with pytest.raises(ValueError, match="subject_id"):
        split_case_bank(rows)


def test_rejects_whitespace_alias_for_case_id(rows):
    rows[-1]["case_id"] = rows[0]["case_id"] + " "
    with pytest.raises(ValueError, match="case_id"):
        split_case_bank(rows)


def test_cli_emits_only_counts_from_external_manifest(rows, tmp_path):
    manifest = tmp_path / "members.csv"
    with manifest.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    script = Path(__file__).resolve().parents[1] / "backend/egra_core/case_folds.py"
    result = subprocess.run([sys.executable, script, manifest], check=True, text=True, capture_output=True)
    assert result.stdout.splitlines() == [
        "fold,memory_records,memory_participants,query_records,query_participants",
        *(f"{k},128,32,32,8" for k in range(1, 6)),
    ]
