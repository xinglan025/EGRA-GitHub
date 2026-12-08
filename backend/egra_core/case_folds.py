"""Validate the participant splits and selected records for the five-fold retrieval study."""
import argparse
from collections import Counter
import csv
from dataclasses import dataclass, field
from pathlib import Path
import sys


FOLDS = range(1, 6)
PARTICIPANTS_PER_SPLIT = {"train": 24, "validation": 8, "test": 8}
RECORD_SPLITS = {"memory": "train", "verification": "train", "query": "test"}


@dataclass
class CaseFold:
    """Original records for one fold, in manifest order within each role."""

    memory: list = field(default_factory=list)
    queries: list = field(default_factory=list)
    verification: list = field(default_factory=list)


def _fold_number(row):
    value = str(row.get("fold", ""))
    if value not in {"1", "2", "3", "4", "5"}:
        raise ValueError("An explicit fold number from 1 to 5 is required.")
    return int(value)


def _identifier(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{key} must be nonempty, without leading or trailing whitespace.")
    return value


def _participant_splits(participants):
    splits = {k: {} for k in FOLDS}
    for row in participants:
        fold = _fold_number(row)
        subject = _identifier(row, "subject_id")
        split = row.get("split")
        if split not in PARTICIPANTS_PER_SPLIT:
            raise ValueError("Each participant split must be train, validation or test.")
        if subject in splits[fold]:
            raise ValueError("A participant must have exactly one assignment per fold.")
        splits[fold][subject] = split

    cohort = set(splits[1])
    test_folds = Counter()
    for assignments in splits.values():
        if Counter(assignments.values()) != PARTICIPANTS_PER_SPLIT:
            raise ValueError("Each fold requires 24 train, 8 validation and 8 test participants.")
        if assignments.keys() != cohort:
            raise ValueError("The same participant cohort must be assigned in every fold.")
        test_folds.update(subject for subject, split in assignments.items() if split == "test")
    if any(test_folds[subject] != 1 for subject in cohort):
        raise ValueError("Each participant must belong to exactly one test fold.")
    return splits


def split_case_bank(records, participants):
    """Apply explicit fold assignments from the two local manifests to the selected records."""
    splits = _participant_splits(participants)
    folds = {k: CaseFold() for k in FOLDS}
    assigned = set()
    case_owners = {}
    for row in records:
        number = _fold_number(row)
        subject = _identifier(row, "subject_id")
        case = _identifier(row, "case_id")
        role = row.get("role")
        if role not in RECORD_SPLITS:
            raise ValueError("Each record role must be memory, verification or query.")
        if splits[number].get(subject) != RECORD_SPLITS[role]:
            raise ValueError(f"The {role} role requires a {RECORD_SPLITS[role]} participant in that fold.")
        if (number, case) in assigned:
            raise ValueError("Each case_id must be unique within its fold.")
        if case_owners.setdefault(case, subject) != subject:
            raise ValueError("A case_id must identify the same participant across folds.")
        assigned.add((number, case))
        fold = folds[number]
        if role == "query":
            fold.queries.append(row)
        elif role == "verification":
            fold.verification.append(row)
        else:
            fold.memory.append(row)

    for number, fold in folds.items():
        candidates = Counter(row["subject_id"] for row in fold.memory + fold.verification)
        if any(candidates[subject] != 4 for subject, split in splits[number].items() if split == "train"):
            raise ValueError("Every training participant must supply four candidates in each training fold.")
        if len(fold.verification) != 24:
            raise ValueError("Each fold must reserve 24 of the 96 candidates for verification, leaving 72 in memory.")
    if sum(len(fold.queries) for fold in folds.values()) != 40:
        raise ValueError("The five folds must contain 40 test queries in total.")
    return folds


def _csv_rows(stream, required):
    reader = csv.DictReader(stream, strict=True)
    columns = reader.fieldnames or []
    if len(columns) != len(set(columns)) or not required.issubset(columns):
        raise ValueError("CSV headers must be unique and include " + ", ".join(sorted(required)) + ".")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"CSV row ending on line {reader.line_num} has the wrong number of fields.")
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Local CSV of selected records and their roles by fold")
    parser.add_argument("--participants", required=True, type=Path, help="Local CSV of participant splits by fold")
    args = parser.parse_args()
    try:
        with (args.manifest.open(encoding="utf-8-sig", newline="") as events,
              args.participants.open(encoding="utf-8-sig", newline="") as roster):
            folds = split_case_bank(_csv_rows(events, {"fold", "subject_id", "case_id", "role"}),
                                    _csv_rows(roster, {"fold", "subject_id", "split"}))
    except OSError:
        parser.exit(1, "Cannot read the supplied local manifests.\n")
    except UnicodeError:
        parser.exit(1, "Local manifests must be UTF-8 CSV files.\n")
    except (ValueError, csv.Error) as error:
        parser.exit(1, f"Cannot partition case bank: {error}\n")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("fold", "memory_records", "memory_participants", "query_records", "query_participants",
                     "candidate_records", "verification_records"))
    for number, fold in folds.items():
        writer.writerow((number, len(fold.memory), len({row["subject_id"] for row in fold.memory}),
                         len(fold.queries), len({row["subject_id"] for row in fold.queries}),
                         len(fold.memory) + len(fold.verification), len(fold.verification)))


if __name__ == "__main__":
    main()
