"""Combine frame alignments and write audit artifacts for the report."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parent


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def write_csv(path: Path, rows: list[dict[str, object]], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    characterization = {
        (row["run"], row["camera"]): row
        for row in read_csv(ROOT / "recording_characterization.csv")
    }
    mapping_fields = [
        "camera", "runA_frame", "runB_frame", "confidence", "match_status",
        "candidate_runB_frame", "global_similarity", "local_margin", "frame_index_basis",
        "runA_video_sha256", "runB_video_sha256", "runA_timestamp_sha256", "runB_timestamp_sha256",
        "timestamp_join_status", "mapping_algorithm", "confidence_cutoff", "similarity_cutoff",
    ]
    combined: list[dict[str, object]] = []
    anchor_rows: list[dict[str, object]] = []
    summary: dict[str, object] = {"confidence_cutoff": 0.65, "cameras": {}}

    for camera in ("cam0", "cam5"):
        source = read_csv(ROOT / f"mapping_{camera}.csv")
        if not source:
            raise ValueError(f"empty mapping for {camera}")
        a_stats = characterization[("runA", camera)]
        b_stats = characterization[("runB", camera)]
        decoded_a = int(a_stats["decoded_rgb_frames"])
        decoded_b = int(b_stats["decoded_rgb_frames"])
        access_units_a = int(a_stats["hevc_picture_access_units"])
        access_units_b = int(b_stats["hevc_picture_access_units"])
        if len(source) != decoded_a:
            raise ValueError(f"{camera}: alignment has {len(source)} frames, expected {decoded_a}")
        if decoded_b > access_units_b or decoded_a > access_units_a:
            raise ValueError(f"{camera}: decoder count exceeds parsed HEVC picture count")

        rows: list[dict[str, object]] = []
        for item in source:
            row = {name: item[name] for name in mapping_fields[:8]}
            row["frame_index_basis"] = "zero_based_decoder_output_ordinal"
            row.update({
                "runA_video_sha256": a_stats["video_sha256"],
                "runB_video_sha256": b_stats["video_sha256"],
                "runA_timestamp_sha256": a_stats["timestamp_sha256"],
                "runB_timestamp_sha256": b_stats["timestamp_sha256"],
                "timestamp_join_status": "unresolved_count_mismatch",
                "mapping_algorithm": "spatial_hog_dtw_v2",
                "confidence_cutoff": "0.65",
                "similarity_cutoff": "0.12",
            })
            rows.append(row)
        # The decoder emitted fewer images than the HEVC parser counted pictures.
        # Preserve the count as unresolved bookkeeping slots; do not guess matches.
        for frame_index in range(decoded_a, access_units_a):
            rows.append({
                "camera": camera,
                "runA_frame": frame_index,
                "runB_frame": "",
                "confidence": "",
                "match_status": "runA_picture_not_emitted_by_decoder",
                "candidate_runB_frame": "",
                "global_similarity": "",
                "local_margin": "",
                "frame_index_basis": "unresolved_source_picture_slot_after_decoder_output",
                "runA_video_sha256": a_stats["video_sha256"],
                "runB_video_sha256": b_stats["video_sha256"],
                "runA_timestamp_sha256": a_stats["timestamp_sha256"],
                "runB_timestamp_sha256": b_stats["timestamp_sha256"],
                "timestamp_join_status": "unresolved_count_mismatch",
                "mapping_algorithm": "spatial_hog_dtw_v2",
                "confidence_cutoff": "0.65",
                "similarity_cutoff": "0.12",
            })
        if len(rows) != access_units_a:
            raise AssertionError(f"{camera}: combined mapping does not cover every runA picture")
        if [int(row["runA_frame"]) for row in rows] != list(range(access_units_a)):
            raise AssertionError(f"{camera}: runA frame indices are not contiguous")

        accepted = [row for row in rows if row["match_status"] == "matched"]
        candidates = [
            int(row["runB_frame"] or row["candidate_runB_frame"])
            for row in rows
            if row["runB_frame"] or row["candidate_runB_frame"]
        ]
        if any(right < left for left, right in zip(candidates, candidates[1:])):
            raise AssertionError(f"{camera}: selected path is not monotonic")
        offsets = [int(row["runB_frame"]) - int(row["runA_frame"]) for row in accepted]
        steps = Counter(right - left for left, right in zip(candidates, candidates[1:]))
        summary["cameras"][camera] = {
            "runA_access_units": access_units_a,
            "runA_decoded": decoded_a,
            "runA_unmatched_low_confidence": sum(row["match_status"] == "low_confidence_no_match" for row in rows),
            "runA_not_emitted_by_decoder": access_units_a - decoded_a,
            "runB_access_units": access_units_b,
            "runB_decoded": decoded_b,
            "accepted_matches": len(accepted),
            "accepted_fraction_of_decoded_runA": round(len(accepted) / decoded_a, 6),
            "median_accepted_confidence": round(float(np.median([float(row["confidence"]) for row in accepted])), 4),
            "median_accepted_similarity": round(float(np.median([float(row["global_similarity"]) for row in accepted])), 4),
            "accepted_offset_min_runB_minus_runA": min(offsets),
            "accepted_offset_median_runB_minus_runA": float(np.median(offsets)),
            "accepted_offset_max_runB_minus_runA": max(offsets),
            "path_step_counts_including_rejected_candidates": dict(sorted(steps.items())),
        }
        combined.extend(rows)

        for anchor in np.rint(np.linspace(0, decoded_a - 1, 20)).astype(int):
            item = source[int(anchor)]
            match = item["runB_frame"] or item["candidate_runB_frame"]
            if not match:
                raise AssertionError("an audit anchor has no candidate")
            center = int(match)
            anchor_rows.append({
                "camera": camera,
                "runA_frame": int(anchor),
                "selected_runB_candidate": center,
                "runB_window_low_inclusive": max(0, center - 2),
                "runB_window_high_inclusive": min(decoded_b - 1, center + 2),
                "automatic_status": item["match_status"],
                "confidence_heuristic": item["confidence"],
            })

    write_csv(ROOT / "mapping_runA_to_runB.csv", combined, mapping_fields)
    write_csv(
        ROOT / "validation_anchor_candidates.csv",
        anchor_rows,
        [
            "camera", "runA_frame", "selected_runB_candidate", "runB_window_low_inclusive",
            "runB_window_high_inclusive", "automatic_status", "confidence_heuristic",
        ],
    )
    (ROOT / "alignment_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )

    figure, axis = plt.subplots(figsize=(9.5, 4.2), constrained_layout=True)
    colors = {"cam0": "#176b87", "cam5": "#8064a2", "withheld": "#d98c24"}
    for camera in ("cam0", "cam5"):
        source = read_csv(ROOT / f"mapping_{camera}.csv")
        x = np.asarray([int(row["runA_frame"]) for row in source])
        candidate = np.asarray([
            int(row["runB_frame"] or row["candidate_runB_frame"])
            for row in source
        ])
        offset = candidate - x
        accepted_mask = np.asarray([row["match_status"] == "matched" for row in source])
        axis.plot(x[accepted_mask], offset[accepted_mask], color=colors[camera], linewidth=1.15,
                  label=f"{camera} accepted")
        axis.scatter(x[~accepted_mask], offset[~accepted_mask], color=colors["withheld"],
                     marker="x", s=24, alpha=0.85,
                     label="withheld: low confidence" if camera == "cam0" else None)
    axis.axhline(0, color="#555555", linestyle="--", linewidth=0.8)
    axis.set_xlabel("runA frame (zero-based picture order)")
    axis.set_ylabel("runB index − runA index (frames)")
    axis.grid(True, alpha=0.2)
    axis.legend(loc="lower left", frameon=False, fontsize=8)
    figure.suptitle("The correspondence drifts along the route", fontsize=12)
    figure.savefig(ROOT / "alignment_overview.png", dpi=160)
    plt.close(figure)

    audit_dir = ROOT / "visual_audit"
    audit_dir.mkdir(exist_ok=True)
    for source in sorted((ROOT / ".work").glob("audit_cam*_*.png")):
        destination = audit_dir / f"{source.stem}.jpg"
        with Image.open(source) as image:
            image.convert("RGB").save(destination, quality=84, optimize=True)
    print(json.dumps(summary, indent=2))
    print(f"wrote {len(combined)} picture rows and {len(anchor_rows)} automatic audit candidates")


if __name__ == "__main__":
    main()
