"""Select participant-held-out case memory and queries for the five-fold retrieval study."""
import argparse
from collections import Counter
import csv
from dataclasses import dataclass, field
from pathlib import Path
import sys


FOLDS = range(1, 6)
MEMBERSHIP_COLUMNS = {f"in_fold_{k}" for k in FOLDS}


@dataclass
class CaseFold:
    """Original records in input order, available to the caller's retrieval pipeline."""

    memory: list = field(default_factory=list)
    queries: list = field(default_factory=list)


def split_case_bank(records):
    """Use each participant's declared test fold once and their records as memory in the other four.

    Records require case_id, subject_id and owner_test_fold. When the five archived
    in_fold_* columns are supplied, their values must agree with this assignment.
    """
    folds = {k: CaseFold() for k in FOLDS}
    case_ids = set()
    owners = {}
    counts = Counter()
    for row in records:
        case_id, subject = row.get("case_id"), row.get("subject_id")
        for name, value in (("case_id", case_id), ("subject_id", subject)):
            if not isinstance(value, str) or not value or value != value.strip():
                raise ValueError(f"{name} must be nonempty, with no leading or trailing whitespace.")
        if case_id in case_ids:
            raise ValueError("Each case_id must be unique.")
        case_ids.add(case_id)
        value = str(row.get("owner_test_fold", ""))
        if value not in {"1", "2", "3", "4", "5"}:
            raise ValueError("Each owner_test_fold must be an integer from 1 to 5.")
        owner = int(value)
        if owners.setdefault(subject, owner) != owner:
            raise ValueError("A participant cannot belong to multiple query folds.")
        counts[subject] += 1

        columns = MEMBERSHIP_COLUMNS.intersection(row)
        if columns and columns != MEMBERSHIP_COLUMNS:
            raise ValueError("Provide all five in_fold_* membership columns together.")
        for k, fold in folds.items():
            held_out = k == owner
            if columns and str(row[f"in_fold_{k}"]) != str(int(not held_out)):
                raise ValueError(f"in_fold_{k} disagrees with the participant's owner_test_fold.")
            if held_out:
                fold.queries.append(row)
            else:
                fold.memory.append(row)

    if any(count != 4 for count in counts.values()):
        raise ValueError("The protocol requires four records per participant.")
    per_fold = Counter(owners.values())
    if any(per_fold[k] != 8 for k in FOLDS):
        raise ValueError("The protocol requires eight participants in each query fold.")
    return folds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="External case-bank CSV with participant fold assignments")
    args = parser.parse_args()
    try:
        with args.manifest.open(encoding="utf-8-sig", newline="") as stream:
            folds = split_case_bank(csv.DictReader(stream))
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"Cannot partition case bank: {error}\n")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("fold", "memory_records", "memory_participants", "query_records", "query_participants"))
    for k, fold in folds.items():
        writer.writerow((k, len(fold.memory), len({row["subject_id"] for row in fold.memory}),
                         len(fold.queries), len({row["subject_id"] for row in fold.queries})))


if __name__ == "__main__":
    main()
