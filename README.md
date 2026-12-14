# Vehicle camera traversal alignment

This folder contains the analysis, the per-picture mapping, the characterization table, and the interview report.

## Start here

- `report.pdf` gives the findings and limits in four pages.
- `mapping_runA_to_runB.csv` is the requested combined mapping. It has one row for every parsed `runA` HEVC picture slot in each camera. `runB_frame` is empty when the mapping is withheld.
- `recording_characterization.csv` holds the measurements behind the recording table.
- `alignment_overview.png`, `validation_anchor_candidates.csv`, `validation_anchor_audit.csv`, and `visual_audit/` make the drift and the 40-frame visual audit inspectable. The candidate list is generated; the audit verdict CSV records the manual review.
- `report.pdf` is the four-page report. `report.md` is the narrative source and `build_report_pdf.py` contains its compact PDF layout.
- `mux_hevc.py`, `decode_frames.ps1`, `characterize_recordings.py`, `align_frames.py`, `make_audit_sheets.py`, `prepare_deliverables.py`, and `build_report_pdf.py` are the analysis utilities.

## Frame indices and statuses

For an emitted picture, `runA_frame` and `runB_frame` are zero-based decoder output order. `mapping_runA_to_runB.csv` carries both source video hashes, both timestamp-file hashes, `frame_index_basis`, the `spatial_hog_dtw_v2` algorithm ID, and the applied thresholds. `timestamp_join_status=unresolved_count_mismatch` is deliberately explicit. The source exports are bare HEVC streams without per-picture presentation timestamps, and the separate timestamp files have more rows than the streams have pictures. Timestamp row numbers therefore are not frame indices and must not be joined by row number.

Windows Media Foundation emitted one fewer `runA` image than the HEVC parser counted pictures, so the CSV has one placeholder slot after decoder output per camera with `match_status=runA_picture_not_emitted_by_decoder`. Its index is a bookkeeping slot, not a proven original frame ID. The decoder also omitted one `runB` picture for `cam0` and two for `cam5`; those cannot be selected as visual candidates. The order-preserving relation between parsed access units and decoder output is assumed for the emitted sequence, because the stream has no external picture IDs. Treat the extra slots as unresolved.

`matched` means confidence heuristic at least 0.65 and appearance similarity at least 0.12. `low_confidence_no_match` means the selected monotonic candidate is retained only in `candidate_runB_frame` for review; the production `runB_frame` stays empty. The numeric `confidence` is a hand-built ranking score, not a calibrated probability. `global_similarity` and `local_margin` are supporting diagnostics, not probabilities either.

## Reproduce

Run from this directory in Windows PowerShell with Python 3.12 and `numpy`, `Pillow`, `scikit-image`, and `matplotlib` installed. `decode_frames.ps1` uses Windows Media Foundation and the HEVC Video Extension.

1. Wrap each elementary stream so Windows can decode its pictures. For example:

   ```powershell
   New-Item -ItemType Directory -Force .work | Out-Null
   python mux_hevc.py 'cam0_20_yuv420p_output.hevc' '.work/runA_cam0.mp4'
   python mux_hevc.py 'cam0_20_yuv420p_output (1).hevc' '.work/runB_cam0.mp4'
   ```

2. Decode to ordered 480×360 JPEGs (repeat for cam5):

   ```powershell
   powershell -ExecutionPolicy Bypass -File decode_frames.ps1 `
     -InputMp4 '.work/runA_cam0.mp4' -OutputDirectory '.work/runA_cam0'
   powershell -ExecutionPolicy Bypass -File decode_frames.ps1 `
     -InputMp4 '.work/runB_cam0.mp4' -OutputDirectory '.work/runB_cam0'
   ```

3. Measure each supplied file and timestamp sequence:

   ```powershell
   python characterize_recordings.py --root . --decoded-root .work `
     --output recording_characterization.csv
   ```

4. Match each camera independently, then combine the mapping and audit artifacts:

   ```powershell
   python align_frames.py --camera cam0 --run-a-dir .work/runA_cam0 `
     --run-b-dir .work/runB_cam0 --output mapping_cam0.csv
   python align_frames.py --camera cam5 --run-a-dir .work/runA_cam5 `
     --run-b-dir .work/runB_cam5 --output mapping_cam5.csv
   python make_audit_sheets.py
   python prepare_deliverables.py
   python build_report_pdf.py
   ```

`validation_anchor_candidates.csv` and the contact sheets are reproducible from the emitted images. `validation_anchor_audit.csv` is the manually reviewed result; rerunning the automatic steps does not create or overwrite those human verdicts.

`mux_hevc.py` gives pictures a temporary constant 10 fps for decoder compatibility, based on the stream's VUI declaration. This is only a decode wrapper; it does not recover capture timestamps. Keep the raw exports and their timestamp files alongside the generated mapping.
