"""Fingerprint and verify the media associated with one persisted run."""
from hashlib import file_digest, sha256

from .dataset import dataset_path


MAX_REPORT_IMAGE_BYTES = 5_000_000


def media_slots(case):
    if not isinstance(case, dict):
        return {}
    slots = {"face": case.get("frame_path"), "movement": case.get("movement_frame_path"),
             "video": case.get("video_path")}
    frames = case.get("movement_frames")
    if isinstance(frames, list):
        for index, frame in enumerate(frames, 1):
            if isinstance(frame, dict):
                slots[f"movement-{index}"] = frame.get("path")
    return {slot: path for slot, path in slots.items() if isinstance(path, str) and path}


def capture_digests(root, paths):
    digests = {}
    for relative in dict.fromkeys(path for path in paths if isinstance(path, str) and path):
        try:
            with dataset_path(root, relative).open("rb") as source:
                digests[relative] = file_digest(source, "sha256").hexdigest()
        except (OSError, ValueError):
            continue  # History can only display assets with a recorded digest.
    return digests


def aligned_face(run):
    case, analysis = run.get("case"), run.get("analysis")
    if not isinstance(case, dict) or not isinstance(analysis, dict):
        return False
    return aligned_face_observation(case, analysis.get("facial"))


def aligned_face_observation(case, facial):
    if not isinstance(facial, dict):
        return False
    relative = case.get("frame_path")
    observed, frame_time = facial.get("time"), facial.get("frame_time_s")
    recorded = case.get("frame_time_s", 12.0)
    return bool(relative and facial.get("available") and facial.get("frame_url") == f"/datasets/{relative}"
                and all(type(value) in (float, int) for value in (observed, frame_time, recorded))
                and abs(observed - frame_time) <= 1e-6 and abs(frame_time - recorded) <= 1e-6)


def verified_media(run, root, slot):
    if slot == "frame":  # The v2 evidence contract names the facial still this way.
        slot = "face"
    case = run.get("case")
    relative = media_slots(case).get(slot)
    if not relative or (slot == "face" and not aligned_face(run)):
        return None
    digests = case.get("media_sha256")
    digest = digests.get(relative) if isinstance(digests, dict) else None
    if slot == "face" and not digest:
        digest = case.get("report_frame_sha256")  # Earlier runs fingerprinted the aligned face only.
    if not digest:
        return None
    try:
        path = dataset_path(root, relative)
        if slot == "video":
            if path.suffix.lower() != ".mp4":
                return None
            contents = path.read_bytes()
            if contents[4:8] != b"ftyp":
                return None
        else:
            if path.suffix.lower() != ".png":
                return None
            with path.open("rb") as source:
                contents = source.read(MAX_REPORT_IMAGE_BYTES + 1)
            if len(contents) > MAX_REPORT_IMAGE_BYTES or not contents.startswith(b"\x89PNG\r\n\x1a\n"):
                return None
    except (OSError, ValueError):
        return None
    return contents if sha256(contents).hexdigest() == digest else None
