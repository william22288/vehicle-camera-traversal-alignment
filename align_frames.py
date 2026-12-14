"""Align two same-camera frame sequences with visual features and a route-order constraint.

Input folders contain zero-based JPEGs made by ``decode_frames.ps1``. Capture
timestamps are deliberately not used because their line counts do not match the
encoded picture counts in the supplied exports.
"""

from __future__ import annotations

import argparse
import csv
import json
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from skimage.feature import hog


@dataclass
class FrameFeatures:
    descriptor: np.ndarray


def image_files(folder: Path) -> list[Path]:
    files = sorted(folder.glob("*.jpg"))
    if not files:
        raise ValueError(f"no JPEG frames in {folder}")
    expected = [f"{i:06d}.jpg" for i in range(len(files))]
    if [p.name for p in files] != expected:
        raise ValueError(f"{folder} must contain continuous, zero-based frame names")
    return files


def frame_descriptor(image: Image.Image) -> np.ndarray:
    """Combine normalized low-resolution luminance with spatial HOG features."""
    gray = image.convert("L").resize((320, 240), Image.Resampling.BILINEAR)
    array = np.asarray(gray, dtype=np.float32) / 255.0
    # Remove the fixed hood strip and slight edge distortion.
    crop = array[18:222, 12:308]

    compact = np.asarray(
        Image.fromarray(np.uint8(crop * 255)).resize((32, 24), Image.Resampling.BILINEAR),
        dtype=np.float32,
    ) / 255.0
    compact -= compact.mean()
    compact /= max(float(compact.std()), 1e-5)
    compact /= max(float(np.linalg.norm(compact)), 1e-5)

    hog_image = np.asarray(
        Image.fromarray(np.uint8(crop * 255)).resize((80, 56), Image.Resampling.BILINEAR),
        dtype=np.float32,
    ) / 255.0
    hog_vector = hog(
        hog_image,
        orientations=9,
        pixels_per_cell=(8, 8),
        cells_per_block=(2, 2),
        transform_sqrt=True,
        feature_vector=True,
    ).astype(np.float32, copy=False)
    hog_vector /= max(float(np.linalg.norm(hog_vector)), 1e-5)

    descriptor = np.concatenate((compact.ravel() * 0.55, hog_vector * 0.835))
    descriptor /= max(float(np.linalg.norm(descriptor)), 1e-5)
    return descriptor


def cache_path(cache_dir: Path, label: str) -> Path:
    return cache_dir / f"{label}_hog_v2.pkl"


def load_features(folder: Path, label: str, cache_dir: Path) -> list[FrameFeatures]:
    files = image_files(folder)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_path(cache_dir, label)
    if cached.exists():
        with cached.open("rb") as stream:
            payload = pickle.load(stream)
        if payload.get("file_count") == len(files) and payload.get("format_version") == 2:
            return payload["features"]

    features: list[FrameFeatures] = []
    for index, path in enumerate(files):
        with Image.open(path) as image:
            features.append(FrameFeatures(frame_descriptor(image)))
        if (index + 1) % 500 == 0 or index + 1 == len(files):
            print(f"{label}: extracted signatures for {index + 1}/{len(files)} frames", flush=True)

    with cached.open("wb") as stream:
        pickle.dump(
            {"file_count": len(files), "format_version": 2, "features": features},
            stream,
            protocol=pickle.HIGHEST_PROTOCOL,
        )
    return features


def monotonic_dtw(similarity: np.ndarray, gap_penalty: float) -> list[tuple[int, int]]:
    """Dynamic time warping with diagonal and one-frame gap transitions."""
    rows, cols = similarity.shape
    cost = 1.0 - similarity
    back = np.zeros((rows, cols), dtype=np.uint8)
    previous = np.full(cols, np.inf, dtype=np.float32)
    previous[0] = cost[0, 0]
    for j in range(1, cols):
        previous[j] = previous[j - 1] + cost[0, j] + gap_penalty
        back[0, j] = 3  # advance runB only

    for i in range(1, rows):
        current = np.full(cols, np.inf, dtype=np.float32)
        current[0] = previous[0] + cost[i, 0] + gap_penalty
        back[i, 0] = 2  # advance runA only
        for j in range(1, cols):
            best = previous[j - 1]
            direction = 1
            vertical = previous[j] + gap_penalty
            if vertical < best:
                best, direction = vertical, 2
            horizontal = current[j - 1] + gap_penalty
            if horizontal < best:
                best, direction = horizontal, 3
            current[j] = best + cost[i, j]
            back[i, j] = direction
        previous = current

    path: list[tuple[int, int]] = []
    i, j = rows - 1, cols - 1
    path.append((i, j))
    while i or j:
        direction = int(back[i, j])
        if direction == 1:
            i -= 1
            j -= 1
        elif direction == 2:
            i -= 1
        elif direction == 3:
            j -= 1
        else:
            raise RuntimeError(f"broken DTW backpointer at ({i}, {j})")
        path.append((i, j))
    path.reverse()
    return path


def confidence(similarity: float, margin: float, coarse_distance: int) -> float:
    appearance = max(0.0, min((similarity - 0.12) / 0.65, 1.0))
    distinctiveness = max(0.0, min(margin / 0.12, 1.0))
    path_agreement = max(0.0, min(1.0 - coarse_distance / 24.0, 1.0))
    value = 0.62 * appearance + 0.23 * distinctiveness + 0.15 * path_agreement
    return float(max(0.0, min(value, 0.99)))


def align(
    camera: str,
    run_a_dir: Path,
    run_b_dir: Path,
    output_csv: Path,
    cache_dir: Path,
    corridor: int,
    gap_penalty: float,
    min_similarity: float,
    min_confidence: float,
) -> dict[str, Any]:
    run_a = load_features(run_a_dir, f"runA_{camera}", cache_dir)
    run_b = load_features(run_b_dir, f"runB_{camera}", cache_dir)
    descriptors_a = np.stack([item.descriptor for item in run_a]).astype(np.float32)
    descriptors_b = np.stack([item.descriptor for item in run_b]).astype(np.float32)
    similarity_matrix = descriptors_a @ descriptors_b.T
    path = monotonic_dtw(similarity_matrix, gap_penalty)

    per_a: list[list[int]] = [[] for _ in run_a]
    for i, j in path:
        per_a[i].append(j)
    if any(not points for points in per_a):
        raise RuntimeError("DTW omitted a runA frame")
    coarse = np.asarray([int(round(np.median(points))) for points in per_a], dtype=np.int32)

    # Refine DTW's frame pairing in a small local window. The Viterbi pass keeps
    # the selected runB index nondecreasing and permits skips/repeats for speed
    # changes and unequal frame counts.
    candidate_scores: list[dict[int, float]] = []
    for i, predicted in enumerate(coarse):
        low = max(0, int(predicted) - corridor)
        high = min(len(run_b) - 1, int(predicted) + corridor)
        candidate_scores.append({j: float(similarity_matrix[i, j]) for j in range(low, high + 1)})

    negative_infinity = -1e12
    dp: list[dict[int, float]] = []
    back: list[dict[int, int]] = []
    expected_step = len(run_b) / max(len(run_a), 1)
    for i, row in enumerate(candidate_scores):
        values: dict[int, float] = {}
        pointers: dict[int, int] = {}
        for j, pair_similarity in row.items():
            if i == 0:
                if j == 0:
                    values[j] = pair_similarity
                    pointers[j] = j
                continue
            best_value = negative_infinity
            best_previous = -1
            for step in range(4):
                previous_j = j - step
                prior = dp[i - 1].get(previous_j, negative_infinity)
                transition_penalty = 0.006 * abs(step - expected_step)
                candidate_value = prior + pair_similarity - transition_penalty
                if candidate_value > best_value:
                    best_value, best_previous = candidate_value, previous_j
            if best_previous >= 0 and best_value > negative_infinity / 2:
                values[j] = best_value
                pointers[j] = best_previous
        dp.append(values)
        back.append(pointers)

    if not dp or len(run_b) - 1 not in dp[-1]:
        selected = coarse.tolist()
    else:
        selected = [0] * len(run_a)
        selected[-1] = len(run_b) - 1
        for i in range(len(run_a) - 1, 0, -1):
            selected[i - 1] = back[i][selected[i]]

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    accepted = 0
    confidence_values: list[float] = []
    with output_csv.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "camera", "runA_frame", "runB_frame", "confidence", "match_status",
                "candidate_runB_frame", "global_similarity", "local_margin",
            ],
        )
        writer.writeheader()
        for i, j in enumerate(selected):
            similarity = float(similarity_matrix[i, j])
            alternatives = [s for k, s in candidate_scores[i].items() if abs(k - j) > 2]
            runner_up = max(alternatives) if alternatives else similarity
            margin = similarity - runner_up
            conf = confidence(similarity, margin, abs(j - int(coarse[i])))
            matched = similarity >= min_similarity and conf >= min_confidence
            if matched:
                accepted += 1
                confidence_values.append(conf)
                run_b_value: int | str = j
                status = "matched"
            else:
                run_b_value = ""
                status = "low_confidence_no_match"
            writer.writerow({
                "camera": camera,
                "runA_frame": i,
                "runB_frame": run_b_value,
                "confidence": f"{conf:.4f}",
                "match_status": status,
                "candidate_runB_frame": j if not matched else "",
                "global_similarity": f"{similarity:.4f}",
                "local_margin": f"{margin:.4f}",
            })

    return {
        "camera": camera,
        "runA_frames": len(run_a),
        "runB_frames": len(run_b),
        "aligned_path_steps": len(path),
        "matched_runA_frames": accepted,
        "unmatched_runA_frames": len(run_a) - accepted,
        "median_confidence_of_matches": float(np.median(confidence_values)) if confidence_values else 0.0,
        "median_similarity_of_matches": float(np.median(similarity_matrix[np.arange(len(run_a)), selected])),
        "mapping_csv": str(output_csv),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", choices=("cam0", "cam5"), required=True)
    parser.add_argument("--run-a-dir", type=Path, required=True)
    parser.add_argument("--run-b-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, default=Path(".work/alignment_cache"))
    parser.add_argument("--corridor", type=int, default=8, help="runB search radius around the coarse DTW path")
    parser.add_argument("--gap-penalty", type=float, default=0.03)
    parser.add_argument("--min-similarity", type=float, default=0.12)
    parser.add_argument("--min-confidence", type=float, default=0.65)
    args = parser.parse_args()
    result = align(
        args.camera, args.run_a_dir, args.run_b_dir, args.output,
        args.cache_dir, args.corridor, args.gap_penalty, args.min_similarity, args.min_confidence,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
