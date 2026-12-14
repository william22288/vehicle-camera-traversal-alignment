---
title: "Same route, different traversals"
subtitle: "Vehicle camera alignment: findings and limitations"
date: "12 December 2026"
geometry: margin=0.62in
fontsize: 9pt
mainfont: Arial
colorlinks: true
---

# Result

I produced a monotonic, same-camera visual correspondence for the two traversals. The CSV contains **5,348 `runA` picture slots** across both cameras: **5,327 accepted matches**, **19 low-confidence abstentions**, and **2 source pictures the decoder did not emit**. An empty `runB_frame` means no usable match is asserted. Confidence is a ranking score, not a probability.

The provided SHA-256 manifest identifies the unsuffixed HEVC exports as `runA` (February 2025) and the files marked `(1)` as `runB` (April 2024). Both cameras within a run have identical timestamp files. The runs share the route and direction, but have different lighting, weather, and vehicle positions.

## 1. Recording characterization

Counts below distinguish pictures found in the raw stream from images the decoder actually emitted. Sizes are filesystem measurements; dimensions and nominal rate are parsed from the HEVC sequence parameter set (SPS/VUI). The raw exports are elementary HEVC streams without a container.

| Run / camera | File size | SPS dimensions | Parsed picture AUs / decoded images |
|:--|--:|:--:|--:|
| runA / cam0 | 128,974,848 B (123.00 MiB) | 1440×1080 | 2,674 / 2,673 |
| runA / cam5 | 121,896,960 B (116.25 MiB) | 1440×1080 | 2,674 / 2,673 |
| runB / cam0 | 69,992,448 B (66.75 MiB) | 1440×1080 | 2,622 / 2,621 |
| runB / cam5 | 63,963,136 B (61.00 MiB) | 1440×1080 | 2,615 / 2,613 |

| Run | Timestamp rows per camera | Local capture window (MYT, UTC+08) | Route span | VUI nominal (declared) | Timestamp cadence (measured) |
|:--|--:|:--|--:|--:|--:|
| runB | 2,663 | 13 Apr 2024, 17:12:41.985–17:17:08.477 | 266.492 s | 10.000 fps | 9.989 fps |
| runA | 2,695 | 28 Feb 2025, 14:24:09.580–14:28:39.174 | 269.595 s | 10.000 fps | 9.993 fps |

The cadence is `(timestamp rows − 1) / (last − first timestamp)`. **That is the measured rate of the timestamp sequence**, not proven per-picture video PTS. The count of timestamp lines does not equal the parsed HEVC picture count: runA has 21 more timestamp lines than pictures per camera; runB has 41 (cam0) or 48 (cam5) more. Thus timestamp line `i` cannot safely be called video frame `i`. If the video spans the full timestamp window, parsed-picture density is approximately 9.919 fps for runA and 9.839 (cam0) / 9.813 (cam5) for runB; this is an inference from counts and route span, not a per-frame measured rate. VUI 10 fps is declared metadata. The `_20_` filename text was not treated as a frame-rate measurement.

Timestamp intervals are calculated by differencing consecutive nanosecond values. The distribution is nearly 100 ms with one long interval in each run:

| Run | Mean | Min | 5th percentile | Median | 95th percentile | Max | Gaps >1.5×median |
|:--|--:|--:|--:|--:|--:|--:|--:|
| runB | 100.110 ms | 87.159 | 95.069 | 100.017 | 104.884 | 396.887 | 1 |
| runA | 100.072 ms | 88.829 | 95.526 | 99.947 | 104.605 | 300.823 | 1 |

Those maxima are roughly 397 ms and 301 ms, consistent with a capture gap or delayed timestamp; the supplied files alone do not establish its cause. Interval statistics describe timestamp rows, not a repaired video timeline. `recording_characterization.csv` contains exact endpoints, hashes, counts, and measurements.

\newpage

## 2. Frame correspondence

### Representation and search

I compared **cam0 only with cam0, and cam5 only with cam5**. Each decoded image is converted to grayscale and resized. A brightness-normalized low-resolution luminance grid captures broad layout; a spatial histogram of oriented gradients (HOG) captures edges and shape. Their normalized concatenation gives a compact descriptor that tolerates some exposure change while retaining road edges, buildings, trees, and other structure.

For each camera, I calculated pairwise cosine similarities, found a global dynamic-time-warping path, then refined candidates locally with a Viterbi pass in an eight-frame corridor. Transitions keep the runB index nondecreasing and allow repeats or skips of up to three frames per runA frame. This fits same-order driving with different speed while blocking arbitrary jumps. The path is global and anchored near each sequence's beginning and end; repeated scenery can still mislead it.

Fixed offsets and timestamp-only joins fail because the pace changes and timestamp rows do not correspond one-for-one to coded pictures. Independent nearest-neighbor matches can jump between repeated buildings or trees. Sparse keypoint matching was not chosen as the primary method: wet glass, traffic occlusion, exposure differences, and moving objects reduce stable local correspondences, while dense pairwise geometric verification is expensive. The chosen appearance descriptor plus route-order constraint is simple to inspect and lets the system abstain.

Confidence combines appearance similarity (62%), margin over candidates more than two frames away (23%), and agreement with the coarse DTW path (15%). Matches below **0.65** or similarity below **0.12** have blank `runB_frame`; the candidate remains in a separate diagnostic column. These weights and thresholds are heuristic and have not been calibrated as probabilities.

![Alignment index drift. A varying offset means a fixed frame offset would be wrong; crosses show low-confidence candidates withheld from the mapping.](alignment_overview.png){width=95%}

Among the decoded runA frames, cam0 accepted 2,667/2,673 (median score 0.850); cam5 accepted 2,660/2,673 (median 0.793). The selected path is monotonic. Its accepted runB-minus-runA offset varies from −111 to +18 frames for cam0 and −110 to +20 for cam5; a single constant offset would fail.

\newpage

## 3. Accuracy and failure cases

I made a systematic visual audit of **40 evenly spaced anchors** (20 per camera). For each runA anchor, I reviewed its selected runB candidate and the neighboring ±2 decoded frames. All **40/40** showed the same route location in that window; **0/40** had a gross route-segment error. The audit set and contact sheets are included as `validation_anchor_audit.csv` and `visual_audit/`.

This is **location-level visual ground truth**, not a surveyed landmark or exact-pair label. It supports route association within a small temporal neighborhood; it does not measure exact nearest-frame accuracy, provide a confidence interval, or establish that all 5,327 accepted pairs are correct. The 99.6% accepted share is coverage after a heuristic cutoff, not accuracy.

The weakest areas are frames dominated by a passing or parked vehicle, dark shadows, raindrops or glare on the lens, and visually repeated housing/trees near the route's return. Cam5 has lower median appearance similarity and more low-confidence frames than cam0. The cutoff withheld 6 decoded cam0 frames and 13 decoded cam5 frames; these should stay unmatched unless manually reviewed. A forced route-order path can carry a wrong local choice through a repeated-looking segment, so high scores do not remove the need for spot checks.

There are also source-data limits. Windows Media Foundation emitted one fewer runA image than parsed picture access units in each camera, and one fewer runB cam0 image and two fewer runB cam5 images. The mapping adds one unresolved `runA` placeholder slot per camera and leaves it blank. For emitted pictures, indices mean zero-based decoder output order. There are no source picture IDs or per-picture presentation timestamps to prove an exact join to the timestamp files; the emitted-picture order follows the decoder output, while the unresolved terminal slots are not assigned a proven original ID. The 10 fps timestamps used in a temporary MP4 wrapper were for decoding only and do not repair this gap.

## 4. Data-preparation policy

For **paired cross-traversal evaluation**, keep a pair only when the decoder emitted both images, `match_status=matched`, the heuristic score is at least 0.80, and a visual quality check finds usable route content. Treat 0.65–0.80 as a manual-review band. Leave lower scores, all abstentions, unresolved decoder slots, severe occlusions, blur, or timestamp-join ambiguity out of paired labels. A usable unmatched image can still be kept as a standalone sample without a cross-run pair label.

For each retained image/pair, attach:

- run ID, camera ID, source-video SHA-256, timestamp-file SHA-256, zero-based decoder output index, and the source-index basis;
- match status, counterpart frame index (null when withheld), confidence heuristic, raw similarity, local margin, algorithm version, and all thresholds;
- decoder, output dimensions, pixel format, decode-emission status, and any gap/occlusion/manual-review flags;
- timestamp value only if its relationship to that exact decoded picture is separately established. Otherwise store it as null with `timestamp_join_status=unresolved_count_mismatch`.

Split model evaluation by traversal/session rather than adjacent frames: neighboring pictures are highly correlated, and sharing them across train and test can make results look better than they are. Keep a human-review label separate from the automated score. These fields make null mappings and uncertain timing visible to downstream users.

## Reproduction notes

`README.md` describes the scripts and commands. In brief: the HEVC parser reads SPS/VUI and counts picture access units; a minimal temporary MP4 enables Windows Media Foundation decoding without re-encoding; image descriptors and constrained DTW create the mapping; a final script combines CSVs, checks contiguous coverage and monotonicity, and writes the drift plot and audit index. Original exports remain the evidence source. No external data or geographic ground truth was used.
