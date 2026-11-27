"""Resolve manifest references relative to the dataset that owns them."""
import json
from hashlib import sha256
from math import isfinite
import re
from pathlib import Path


CASE_PATTERN = r"^[A-Z0-9][A-Z0-9_-]{0,63}$"


def dataset_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("Dataset file path must be a nonempty string")
    reference = Path(relative)
    if reference.anchor:
        raise ValueError("Dataset file paths must be relative")
    root = Path(root).resolve()
    resolved = (root / reference).resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError("Dataset file path escapes the dedicated root or names the root itself")
    return resolved


class SensingInputs:
    """Read the bytes used by a sensing attempt and optionally record their digests."""

    def __init__(self, root: Path, digests: dict | None = None):
        self.root = root
        self.digests = digests

    def read(self, relative: str) -> bytes:
        contents = dataset_path(self.root, relative).read_bytes()
        if self.digests is not None:
            self.digests[relative] = sha256(contents).hexdigest()
        return contents


def read_manifest(root: Path):
    cases = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(cases, list):
        raise ValueError("Dataset manifest must be a list of cases")
    seen = set()
    for index, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            raise ValueError(f"Dataset manifest entry {index} must be an object")
        case_id = case.get("case_id", "")
        if not isinstance(case_id, str) or not re.fullmatch(CASE_PATTERN, case_id) or case_id in seen:
            raise ValueError("Invalid or duplicate case identifier in dataset manifest")
        seen.add(case_id)
        if case.get("source_kind") != "synthetic":
            raise ValueError("Offline demonstration cases must be labeled synthetic")
        for key in ("signal_path", "face_au_path", "frame_path", "movement_frame_path", "video_path"):
            if case.get(key) is not None:
                dataset_path(root, case[key])
        frames = case.get("movement_frames")
        if frames is not None:
            if not isinstance(frames, list):
                raise ValueError(f"{case_id}: movement_frames must be a list")
            for frame in frames:
                time = frame.get("time_s") if isinstance(frame, dict) else None
                if type(time) not in (int, float) or not isfinite(time) or time < 0:
                    raise ValueError(f"{case_id}: movement frame needs a finite nonnegative timestamp")
                duration = case.get("duration_s")
                if type(duration) in (int, float) and time > duration:
                    raise ValueError(f"{case_id}: movement frame exceeds the recording duration")
                dataset_path(root, frame.get("path"))
    return cases
