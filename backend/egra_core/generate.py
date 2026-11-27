"""Seeded synthetic evidence, with calibration and generation truth kept separate.

Run from egra_demo with PYTHONPATH=backend: python -m egra_core.generate.
No participant imagery, downloaded models, or network access is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.signal import butter, sosfiltfilt


RATE = 1000
DURATION = 24
EVENT = (9.0, 16.5)
LABELS = ("none", "mild", "moderate", "severe")
MOVEMENT_TIMES = (6.0, 9.0, 12.0, 16.0)


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _noise(rng: np.random.Generator, count: int) -> np.ndarray:
    filtered = sosfiltfilt(butter(3, [30, 250], fs=RATE, btype="bandpass", output="sos"), rng.normal(size=count))
    return filtered / np.sqrt(np.mean(filtered**2))


def _envelope(times: np.ndarray) -> np.ndarray:
    # Finite 150 ms edge ramps, rather than abrupt discontinuities.
    return np.minimum(np.clip((times - EVENT[0]) / 0.15, 0, 1), np.clip((EVENT[1] - times) / 0.15, 0, 1))


def _calibration(seed: int) -> dict:
    """Independent reference draws, not features or labels from demo signals."""
    rng = np.random.default_rng(seed + 100_000)
    references = []
    for level, gain in enumerate((1.0, 1.8, 2.8, 4.0)):
        features = []
        for _ in range(32):
            baseline = 0.04 * _noise(rng, 2000)
            active = 0.04 * gain * np.exp(rng.normal(0, 0.13)) * _noise(rng, 2000)
            features.append(float(np.log(np.sqrt(np.mean(active**2)) / np.sqrt(np.mean(baseline**2)))))
        references.append({"label": LABELS[level], "level": level, "synthetic_nprs_reference": [0, 2, 5, 8][level],
                           "log_rms_contrast_samples": features})
    return {"source_kind": "synthetic", "method": "Independent seeded synthetic EMG reference prototypes; no clinical training",
            "seed": seed + 100_000, "feature": "natural logarithm of active/rest RMS contrast", "references": references}


def _frame(case: dict, time: float) -> Image.Image:
    """Schematic only: a joint/device sketch and synthetic AU panel."""
    canvas = Image.new("RGB", (640, 360), "#eef1f1")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=16)
    small = ImageFont.load_default(size=13)
    draw.rectangle((0, 0, 640, 44), fill="#245c5b")
    draw.text((18, 12), "SYNTHETIC SCHEMATIC | EGRA", fill="white", font=font)
    draw.text((18, 56), f"{case['case_id']}  |  t = {time:05.2f} s", fill="#203f48", font=font)
    draw.text((18, 82), "Stair descent - left knee - C2", fill="#52707a", font=small)
    angle = 15 * np.sin(time * 2.3)
    knee_x = 155 + int(angle)
    draw.line((120, 112, knee_x, 200), fill="#617b85", width=23)
    draw.line((knee_x, 200, 210, 282), fill="#617b85", width=23)
    draw.ellipse((knee_x - 26, 174, knee_x + 26, 226), fill="#f8f9f6", outline="#45626b", width=4)
    draw.rectangle((knee_x - 32, 190, knee_x + 32, 211), fill="#b28566")
    event_active = EVENT[0] <= time <= EVENT[1]
    draw.ellipse((knee_x - 39, 192, knee_x - 21, 211), fill="#c36d4e" if event_active else "#6b948f")
    draw.text((30, 298), "Medial contact / strap / liner", fill="#45626b", font=small)
    draw.rounded_rectangle((304, 106, 620, 310), radius=12, fill="white", outline="#d3dedd")
    draw.text((324, 121), "AU evidence (generated numbers)", fill="#203f48", font=small)
    if case["face_au_path"] is None:
        draw.text((324, 162), "FACIAL EVIDENCE MISSING", fill="#b05e44", font=small)
    else:
        intensity = float(_envelope(np.array([time]))[0] * np.exp(-((time - 12) / 3.2)**2))
        for index, (label, scale) in enumerate((("AU4", 1.8), ("AU7", 1.9), ("AU10", 1.5))):
            y = 158 + index * 36
            draw.text((324, y), label, fill="#52707a", font=small)
            draw.rectangle((380, y, 596, y + 15), fill="#e6eeec")
            draw.rectangle((380, y, 380 + int(216 * intensity * scale / 5), y + 15), fill="#6c9690")
        draw.text((324, 276), "No photograph or real participant", fill="#52707a", font=small)
    draw.text((18, 338), "Illustration only. Signal/AU/text are explicitly synthetic demo data.", fill="#52707a", font=small)
    return canvas


def _movement_frame(case: dict, time: float) -> Image.Image:
    """New portrait movement sketch, synchronized to the existing schematic clock.

    This is illustrative kinematics, not a measured participant or clinical model.
    The knee displacement uses the same time-driven angle as the video; the
    contact accent uses the signal generator's envelope without reading truth.
    """
    canvas = Image.new("RGB", (360, 640), "#edf2f4")
    draw = ImageDraw.Draw(canvas)
    title = ImageFont.load_default(size=17)
    small = ImageFont.load_default(size=13)
    tiny = ImageFont.load_default(size=11)
    ink, muted, teal, copper = "#294653", "#79909c", "#4c8984", "#b48264"
    draw.rounded_rectangle((16, 16, 344, 624), radius=18, fill="#f8fafb", outline="#d9e3e7")
    draw.rounded_rectangle((30, 30, 125, 51), radius=5, fill="#e2eeec")
    draw.text((39, 35), "SYNTHETIC", fill=teal, font=tiny)
    draw.text((30, 65), "Stair descent", fill=ink, font=title)
    draw.text((30, 91), "LEFT KNEE  /  C2", fill=muted, font=small)
    draw.text((252, 36), f"{time:04.1f} s", fill=ink, font=small)
    draw.line((30, 119, 330, 119), fill="#e0e7ea", width=1)

    # Stair outline sits behind a cropped, faceless body and dominant braced leg.
    draw.line((34, 452, 103, 452, 103, 500, 190, 500, 190, 548,
               277, 548, 277, 577, 329, 577), fill="#ccd8de", width=3)
    draw.line((36, 467, 100, 467), fill="#e4ebef", width=2)
    draw.line((107, 515, 187, 515), fill="#e4ebef", width=2)
    draw.line((194, 563, 273, 563), fill="#e4ebef", width=2)
    hip = (125, 252)
    knee = (170 + int(15 * np.sin(time * 2.3)), 383)
    ankle = (238, 529)
    draw.line((137, 150, hip[0], hip[1]), fill="#8fa3ad", width=32)
    draw.line((132, 169, 190, 211, 202, 261), fill="#c0cdd3", width=13)
    draw.line((hip[0], hip[1], 97, 368, 77, 440), fill="#c6d2d8", width=23)
    draw.line((77, 440, 112, 446), fill="#a9bdc7", width=12)
    draw.line((*hip, *knee), fill="#718c9b", width=35)
    draw.line((*knee, *ankle), fill="#718c9b", width=31)
    draw.line((*ankle, 275, 534), fill=ink, width=15)
    draw.ellipse((hip[0] - 8, hip[1] - 8, hip[0] + 8, hip[1] + 8), fill="#e3ebee", outline=muted, width=2)

    # Brace shell, joint, and two straps are drawn directly; no photo editing.
    kx, ky = knee
    draw.line((kx - 13, ky - 53, kx - 8, ky + 49), fill=teal, width=13)
    draw.line((kx + 19, ky - 45, kx + 29, ky + 45), fill=teal, width=10)
    draw.ellipse((kx - 25, ky - 27, kx + 27, ky + 27), fill="#e1edeb", outline=teal, width=4)
    draw.ellipse((kx - 10, ky - 10, kx + 12, ky + 12), fill="#fafcfb", outline=ink, width=2)
    draw.line((kx - 27, ky - 34, kx + 24, ky - 21), fill=copper, width=11)
    draw.line((kx - 17, ky + 31, kx + 36, ky + 42), fill=copper, width=11)
    active = float(_envelope(np.array([time]))[0])
    draw.ellipse((kx - 33, ky - 8, kx - 19, ky + 6),
                 fill="#bb7656" if active > 0 else "#7fa5a1", outline="#fafcfb", width=2)
    draw.line((kx + 30, ky - 7, 281, 343), fill=muted, width=1)
    draw.text((279, 321), "C2", fill=teal, font=small)
    draw.text((30, 581), f"{case['case_id']}  |  time_s: {time:.1f}", fill=ink, font=small)
    draw.text((30, 603), "Illustrative motion / no participant image", fill=muted, font=tiny)
    return canvas


def _video(folder: Path, case: dict) -> None:
    _frame(case, 12).save(folder / "frame.png")
    with tempfile.TemporaryDirectory(prefix="egra_data_frames_") as temporary:
        frames = Path(temporary)
        for index in range(DURATION * 4):
            _frame(case, index / 4).save(frames / f"{index:03d}.png")
        subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
             "-framerate", "4", "-i", str(frames / "%03d.png"), "-an", "-c:v", "libx264",
             "-threads", "1", "-preset", "veryfast", "-crf", "25", "-pix_fmt", "yuv420p",
             "-fflags", "+bitexact", "-flags:v", "+bitexact", "-map_metadata", "-1",
             "-movflags", "+faststart", str(folder / "video.mp4")], check=True,
        )


def generate_dataset(root: Path) -> list[dict]:
    """Write all three complete synthetic cases; deterministic on the same platform."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    scenarios = (
        ("A24", 2026100701, "内侧压迫 · 内衬可调", "medial contact with migration prior", True, True),
        ("FACE_MISSING", 2026100702, "面部证据缺失 · 需要复核", "missing facial evidence", True, True),
        ("LOCKED_LINER", 2026100703, "内衬固定 · 保持稳定边界", "fixed liner conflicts with retention", True, False),
    )
    manifest = []
    times = np.arange(DURATION * RATE, dtype=float) / RATE
    for case_id, seed, title, scenario, migration, adjustable in scenarios:
        folder = root / case_id
        folder.mkdir(parents=True, exist_ok=True)
        available = case_id != "FACE_MISSING"
        raw_text = "下楼梯时，左膝内侧接触处有明显压迫，绑带勒得太紧；之前发生过下滑，希望缓解压迫同时保持稳定。"
        case = {"case_id": case_id, "title": title, "scenario": scenario, "source_kind": "synthetic",
                "seed": seed, "sampling_rate_hz": RATE, "duration_s": DURATION,
                "signal_path": f"{case_id}/signal.csv", "face_au_path": f"{case_id}/face_au.csv" if available else None,
                "video_path": f"{case_id}/video.mp4", "frame_path": f"{case_id}/frame.png",
                "movement_frame_path": f"{case_id}/movement-03.png",
                "movement_frames": [{"time_s": time, "path": f"{case_id}/movement-{index:02d}.png"}
                                    for index, time in enumerate(MOVEMENT_TIMES, start=1)],
                "raw_text": raw_text, "anchor": {"start": 8, "end": 18},
                "participant": {"id": f"SYN-{case_id}", "prior_migration": migration},
                "task": "stair descent", "configuration": "C2", "side": "left",
                "product": {"liner_adjustable": adjustable}, "synthetic_label": "SYNTHETIC / 合成演示数据"}
        rng = np.random.default_rng(seed)
        envelope = _envelope(times)
        medial = 0.04 * _noise(rng, len(times)) * (1 + 1.8 * envelope)
        lateral = 0.038 * _noise(rng, len(times)) * (1 + 0.25 * envelope)
        np.savetxt(folder / "signal.csv", np.column_stack((times, medial, lateral)), delimiter=",",
                   header="time_s,emg_medial,emg_lateral", comments="", fmt=("%.3f", "%.8f", "%.8f"))
        if available:
            face_times = np.arange(DURATION * 10) / 10
            intensity = _envelope(face_times) * np.exp(-((face_times - 12) / 3.2)**2)
            quality = 0.94 - 0.01 * np.cos(face_times)
            au43 = (intensity > 0.96).astype(float)
            rows = np.column_stack((face_times, quality, 1.8 * intensity, 0.4 * intensity, 1.9 * intensity,
                                    0.8 * intensity, 1.5 * intensity, au43))
            np.savetxt(folder / "face_au.csv", rows, delimiter=",", comments="", fmt="%.4f",
                       header="time_s,confidence,AU4,AU6,AU7,AU9,AU10,AU43")
        _write_json(folder / "calibration.json", _calibration(seed))
        _write_json(folder / "ground_truth.json", {
            "source_kind": "synthetic", "not_for_inference": True, "event": {"start": EVENT[0], "end": EVENT[1]},
            "medial_rms_gain": 2.8, "synthetic_nprs_reference": 5, "synthetic_severity_level": 2,
            "rules": ["contact discomfort -> decrease strap preload and increase cushion contact area",
                      "migration prior -> preserve stabilization; strap decrease requires liner retention increase",
                      "fixed liner -> liner retention increase infeasible"],
        })
        _video(folder, case)
        filenames = ["signal.csv", "calibration.json", "ground_truth.json", "video.mp4", "frame.png"]
        for index, time in enumerate(MOVEMENT_TIMES, start=1):
            filename = f"movement-{index:02d}.png"
            _movement_frame(case, time).save(folder / filename)
            filenames.append(filename)
        if available:
            filenames.append("face_au.csv")
        _write_json(folder / "provenance.json", {
            "source_kind": "synthetic", "seed": seed, "sampling_rate_hz": RATE, "duration_s": DURATION,
            "label": "SYNTHETIC / 合成演示数据", "generator": "egra_core.generate v1",
            "video": "Pillow schematic PNG frames encoded by local imageio_ffmpeg; no real imagery",
            "movement_frames": [{**frame, "width": 360, "height": 640} for frame in case["movement_frames"]],
            "movement_method": "Pillow portrait leg/brace/stair sketch; video-clock knee displacement and signal envelope; no measured kinematics",
            "reproducibility": "Byte-reproducible on the same Python/library/platform versions; fixed seed and single-thread encoding",
            "sha256": {filename: hashlib.sha256((folder / filename).read_bytes()).hexdigest() for filename in filenames},
        })
        manifest.append(case)
    _write_json(root / "manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate explicitly synthetic EGRA demonstration data")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2] / "datasets")
    args = parser.parse_args()
    cases = generate_dataset(args.root)
    print(f"Generated {len(cases)} SYNTHETIC cases in {args.root.resolve()}")


if __name__ == "__main__":
    main()
