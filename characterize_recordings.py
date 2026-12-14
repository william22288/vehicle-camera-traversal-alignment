"""Measure the supplied HEVC exports, timestamp cadence, and decoder outputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import statistics
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from mux_hevc import access_units, nal_type, parse_sps, split_nals


FILES = {
    ("runA", "cam0"): (
        "cam0_20_yuv420p_output.hevc",
        "cam0_20_yuv420p_output.hevc.timestamps.txt",
        "runA_cam0",
    ),
    ("runA", "cam5"): (
        "cam5_20_yuv420p_output.hevc",
        "cam5_20_yuv420p_output.hevc.timestamps.txt",
        "runA_cam5",
    ),
    ("runB", "cam0"): (
        "cam0_20_yuv420p_output (1).hevc",
        "cam0_20_yuv420p_output.hevc.timestamps (1).txt",
        "runB_cam0",
    ),
    ("runB", "cam5"): (
        "cam5_20_yuv420p_output (1).hevc",
        "cam5_20_yuv420p_output.hevc.timestamps (1).txt",
        "runB_cam5",
    ),
}


def iso_epoch_ns(value: int, zone: timezone | ZoneInfo) -> str:
    seconds, nanoseconds = divmod(value, 1_000_000_000)
    instant = datetime.fromtimestamp(seconds, tz=timezone.utc).astimezone(zone)
    return instant.strftime("%Y-%m-%d %H:%M:%S") + f".{nanoseconds:09d} {instant.tzname()}"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def characterize(root: Path, decoded_root: Path, output: Path) -> None:
    local_zone = ZoneInfo("Asia/Kuala_Lumpur")
    rows = []
    for (run, camera), (video_name, timestamp_name, decoded_name) in FILES.items():
        video_path = root / video_name
        timestamp_path = root / timestamp_name
        if not video_path.is_file() or not timestamp_path.is_file():
            raise FileNotFoundError(f"missing input for {run}/{camera}")
        stamps = [int(line) for line in timestamp_path.read_text(encoding="ascii").splitlines() if line.strip()]
        if len(stamps) < 2 or any(b <= a for a, b in zip(stamps, stamps[1:])):
            raise ValueError(f"invalid or non-increasing timestamps in {timestamp_path.name}")

        intervals_ms = np.diff(np.asarray(stamps, dtype=np.int64)).astype(np.float64) / 1e6
        median_ms = float(np.median(intervals_ms))
        nals = split_nals(video_path.read_bytes())
        sps = next((nal for nal in nals if nal_type(nal) == 33), None)
        if sps is None:
            raise ValueError(f"SPS NAL not found in {video_path.name}")
        stream_info = parse_sps(sps)
        picture_count = len(access_units(nals))
        decoded_dir = decoded_root / decoded_name
        decoded_count = len(list(decoded_dir.glob("*.jpg"))) if decoded_dir.is_dir() else ""
        duration_seconds = (stamps[-1] - stamps[0]) / 1e9

        rows.append({
            "run": run,
            "camera": camera,
            "video_file": video_name,
            "video_sha256": sha256(video_path),
            "video_bytes": video_path.stat().st_size,
            "video_mib": f"{video_path.stat().st_size / (1024 ** 2):.2f}",
            "resolution_sps": f"{stream_info['width']}x{stream_info['height']}",
            "bit_depth_sps": stream_info["luma_depth"],
            "nominal_fps_vui_declared": f"{stream_info['vui_fps']:.3f}" if stream_info["vui_fps"] else "",
            "hevc_picture_access_units": picture_count,
            "decoded_rgb_frames": decoded_count,
            "timestamp_file": timestamp_name,
            "timestamp_sha256": sha256(timestamp_path),
            "timestamp_rows": len(stamps),
            "timestamp_start_utc": iso_epoch_ns(stamps[0], timezone.utc),
            "timestamp_end_utc": iso_epoch_ns(stamps[-1], timezone.utc),
            "timestamp_start_myt": iso_epoch_ns(stamps[0], local_zone),
            "timestamp_end_myt": iso_epoch_ns(stamps[-1], local_zone),
            "route_duration_s": f"{duration_seconds:.9f}",
            "timestamp_cadence_fps_measured": f"{(len(stamps) - 1) / duration_seconds:.6f}",
            "picture_density_fps_if_spanning_route_window": f"{picture_count / duration_seconds:.6f}",
            "interval_mean_ms": f"{statistics.fmean(intervals_ms):.6f}",
            "interval_min_ms": f"{float(intervals_ms.min()):.6f}",
            "interval_p05_ms": f"{float(np.percentile(intervals_ms, 5)):.6f}",
            "interval_median_ms": f"{median_ms:.6f}",
            "interval_p95_ms": f"{float(np.percentile(intervals_ms, 95)):.6f}",
            "interval_max_ms": f"{float(intervals_ms.max()):.6f}",
            "interval_gt_1_5x_median_count": int(np.sum(intervals_ms > 1.5 * median_ms)),
        })

    fields = list(rows[0])
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(
            f"{row['run']} {row['camera']}: {row['hevc_picture_access_units']} AUs, "
            f"{row['decoded_rgb_frames']} decoded, {row['timestamp_rows']} timestamp rows, "
            f"{row['resolution_sps']}, VUI {row['nominal_fps_vui_declared']} fps"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--decoded-root", type=Path, default=Path(".work"))
    parser.add_argument("--output", type=Path, default=Path("recording_characterization.csv"))
    args = parser.parse_args()
    characterize(args.root, args.decoded_root, args.output)


if __name__ == "__main__":
    main()
