"""Wrap Annex-B HEVC camera exports in a minimal MP4 for Windows decoding.

This is a small project utility, not a general-purpose muxer. It accepts the
stack's single-layer Annex-B HEVC streams and writes one sample per picture.
"""

from __future__ import annotations

import argparse
import re
import struct
from pathlib import Path

START = re.compile(b"\x00\x00(?:\x00)?\x01")


def split_nals(data: bytes) -> list[bytes]:
    starts = list(START.finditer(data))
    out = []
    for i, match in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(data)
        nal = data[match.end():end]
        if nal:
            out.append(nal)
    return out


def nal_type(nal: bytes) -> int:
    if len(nal) < 2:
        raise ValueError("short HEVC NAL unit")
    return (nal[0] >> 1) & 0x3F


def rbsp(data: bytes) -> bytes:
    result = bytearray()
    zeros = 0
    for value in data:
        if zeros >= 2 and value == 3:
            zeros = 0
            continue
        result.append(value)
        zeros = zeros + 1 if value == 0 else 0
    return bytes(result)


class BitReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def read(self, count: int) -> int:
        if self.pos + count > len(self.data) * 8:
            raise ValueError("truncated HEVC parameter set")
        result = 0
        for _ in range(count):
            result = (result << 1) | ((self.data[self.pos // 8] >> (7 - self.pos % 8)) & 1)
            self.pos += 1
        return result

    def ue(self) -> int:
        zeros = 0
        while self.read(1) == 0:
            zeros += 1
            if zeros > 31:
                raise ValueError("invalid Exp-Golomb value")
        return ((1 << zeros) - 1) + (self.read(zeros) if zeros else 0)

    def se(self) -> int:
        code = self.ue()
        return (code + 1) // 2 if code & 1 else -(code // 2)


def skip_scaling_list_data(bits: BitReader) -> None:
    for size_id in range(4):
        step = 3 if size_id == 3 else 1
        for _matrix_id in range(0, 6, step):
            if not bits.read(1):
                bits.ue()
            else:
                if size_id > 1:
                    bits.se()
                coefficient_count = min(64, 1 << (4 + (size_id << 1)))
                for _ in range(coefficient_count):
                    bits.se()


def skip_short_term_ref_pic_set(bits: BitReader, index: int, counts: list[int]) -> int:
    if index and bits.read(1):
        bits.read(1)  # delta_rps_sign
        bits.ue()  # abs_delta_rps_minus1
        reference_count = counts[index - 1]
        used_count = 0
        for _ in range(reference_count + 1):
            used = bits.read(1)
            use_delta = bits.read(1) if not used else 0
            if used or use_delta:
                used_count += 1
        return used_count

    negative = bits.ue()
    positive = bits.ue()
    for _ in range(negative + positive):
        bits.ue()  # delta_poc_minus1
        bits.read(1)  # used_by_curr_pic_flag
    return negative + positive


def read_vui_timing(bits: BitReader) -> tuple[int, int] | None:
    if not bits.read(1):  # vui_parameters_present_flag
        return None
    if bits.read(1):  # aspect_ratio_info_present_flag
        aspect_ratio_idc = bits.read(8)
        if aspect_ratio_idc == 255:
            bits.read(16)
            bits.read(16)
    if bits.read(1):  # overscan_info_present_flag
        bits.read(1)
    if bits.read(1):  # video_signal_type_present_flag
        bits.read(3)
        bits.read(1)
        if bits.read(1):  # colour_description_present_flag
            bits.read(8)
            bits.read(8)
            bits.read(8)
    if bits.read(1):  # chroma_loc_info_present_flag
        bits.ue()
        bits.ue()
    bits.read(1)  # neutral_chroma_indication_flag
    bits.read(1)  # field_seq_flag
    bits.read(1)  # frame_field_info_present_flag
    if bits.read(1):  # default_display_window_flag
        for _ in range(4):
            bits.ue()
    if not bits.read(1):  # vui_timing_info_present_flag
        return None
    return bits.read(32), bits.read(32)  # num_units_in_tick, time_scale


def parse_sps(sps: bytes) -> dict[str, int]:
    """Read SPS profile and coded display size (including conformance crop)."""
    bits = BitReader(rbsp(sps[2:]))
    bits.read(4)  # sps_video_parameter_set_id
    max_sub_layers_minus1 = bits.read(3)
    nested = bits.read(1)
    profile_space = bits.read(2)
    tier = bits.read(1)
    profile = bits.read(5)
    compatibility = bits.read(32)
    constraints = bits.read(48)
    level = bits.read(8)
    sub_profile = [bits.read(1) for _ in range(max_sub_layers_minus1)]
    sub_level = [bits.read(1) for _ in range(max_sub_layers_minus1)]
    if max_sub_layers_minus1:
        for _ in range(max_sub_layers_minus1, 8):
            bits.read(2)
    for i in range(max_sub_layers_minus1):
        if sub_profile[i]:
            bits.read(88)
        if sub_level[i]:
            bits.read(8)

    bits.ue()  # sps_seq_parameter_set_id
    chroma = bits.ue()
    separate_plane = bits.read(1) if chroma == 3 else 0
    coded_width = bits.ue()
    coded_height = bits.ue()
    has_crop = bits.read(1)
    crop = tuple(bits.ue() for _ in range(4)) if has_crop else (0, 0, 0, 0)
    luma_depth = bits.ue() + 8
    chroma_depth = bits.ue() + 8
    sub_width = 1 if chroma in (0, 3) else 2
    sub_height = 2 if chroma == 1 else 1
    if separate_plane:
        sub_width = sub_height = 1
    width = coded_width - (crop[0] + crop[1]) * sub_width
    height = coded_height - (crop[2] + crop[3]) * sub_height
    log2_max_poc_lsb = bits.ue() + 4
    ordering_present = bits.read(1)
    first_layer = 0 if ordering_present else max_sub_layers_minus1
    for _ in range(first_layer, max_sub_layers_minus1 + 1):
        bits.ue()
        bits.ue()
        bits.ue()
    for _ in range(6):
        bits.ue()
    scaling_list_enabled = bits.read(1)
    if scaling_list_enabled and bits.read(1):
        skip_scaling_list_data(bits)
    bits.read(1)  # amp_enabled_flag
    bits.read(1)  # sample_adaptive_offset_enabled_flag
    if bits.read(1):  # pcm_enabled_flag
        bits.read(8)
        bits.ue()
        bits.ue()
        bits.read(1)
    short_term_count = bits.ue()
    rps_counts: list[int] = []
    for index in range(short_term_count):
        rps_counts.append(skip_short_term_ref_pic_set(bits, index, rps_counts))
    if bits.read(1):  # long_term_ref_pics_present_flag
        for _ in range(bits.ue()):
            bits.read(log2_max_poc_lsb)
            bits.read(1)
    bits.read(1)  # sps_temporal_mvp_enabled_flag
    bits.read(1)  # strong_intra_smoothing_enabled_flag
    timing = read_vui_timing(bits)
    return {
        "profile_space": profile_space,
        "tier": tier,
        "profile": profile,
        "compatibility": compatibility,
        "constraints": constraints,
        "level": level,
        "max_sub_layers": max_sub_layers_minus1 + 1,
        "nested": nested,
        "chroma": chroma,
        "luma_depth": luma_depth,
        "chroma_depth": chroma_depth,
        "width": width,
        "height": height,
        "vui_num_units_in_tick": timing[0] if timing else 0,
        "vui_time_scale": timing[1] if timing else 0,
        "vui_fps": timing[1] / timing[0] if timing and timing[0] else 0.0,
    }


def access_units(nals: list[bytes]) -> list[list[bytes]]:
    """Split a single-layer Annex-B stream at first-slice picture boundaries."""
    prefix: list[bytes] = []
    current: list[bytes] = []
    has_picture = False
    result: list[list[bytes]] = []
    for nal in nals:
        kind = nal_type(nal)
        if kind <= 31:
            first_slice = rbsp(nal[2:])[0] >> 7
            if first_slice:
                if has_picture:
                    result.append(current)
                current = prefix + [nal]
                prefix = []
                has_picture = True
            elif has_picture:
                current.append(nal)
            else:
                prefix.append(nal)
        elif kind == 40 and has_picture:  # suffix SEI belongs to current picture
            current.append(nal)
        elif kind not in (36, 37):  # keep prefix metadata for the next picture
            if has_picture:
                prefix.append(nal)
            else:
                prefix.append(nal)
    if has_picture:
        result.append(current)
    return result


def box(kind: bytes, payload: bytes) -> bytes:
    size = len(payload) + 8
    if size <= 0xFFFFFFFF:
        return struct.pack(">I4s", size, kind) + payload
    return struct.pack(">I4sQ", 1, kind, size + 8) + payload


def fullbox(kind: bytes, version: int, flags: int, payload: bytes) -> bytes:
    return box(kind, bytes([version]) + flags.to_bytes(3, "big") + payload)


def hvcc(sps: bytes, vps: bytes, pps: bytes, info: dict[str, int]) -> bytes:
    header = bytes([
        1,
        (info["profile_space"] << 6) | (info["tier"] << 5) | info["profile"],
    ])
    header += info["compatibility"].to_bytes(4, "big")
    header += info["constraints"].to_bytes(6, "big")
    header += bytes([info["level"]])
    header += (0xF000).to_bytes(2, "big")  # reserved + min_spatial_segmentation_idc
    header += bytes([0xFC | 0])  # reserved + parallelismType unknown
    header += bytes([0xFC | info["chroma"]])
    header += bytes([0xF8 | (info["luma_depth"] - 8)])
    header += bytes([0xF8 | (info["chroma_depth"] - 8)])
    header += (0).to_bytes(2, "big")  # avgFrameRate: unspecified
    header += bytes([
        (0 << 6) | (info["max_sub_layers"] << 3) | (info["nested"] << 2) | 3,
        3,
    ])  # 4-byte NAL lengths
    arrays = []
    for kind, nal in ((32, vps), (33, sps), (34, pps)):
        # Mark parameter sets as potentially incomplete because this stream also
        # carries refreshed sets in-band around random-access pictures.
        arrays.append(bytes([kind]) + (1).to_bytes(2, "big") + len(nal).to_bytes(2, "big") + nal)
    return box(b"hvcC", header + bytes([len(arrays)]) + b"".join(arrays))


def make_mp4(stream_path: Path, output_path: Path, fps: float = 10.0) -> tuple[int, dict[str, int]]:
    nals = split_nals(stream_path.read_bytes())
    by_type: dict[int, list[bytes]] = {}
    for nal in nals:
        by_type.setdefault(nal_type(nal), []).append(nal)
    for required in (32, 33, 34):
        if required not in by_type:
            raise ValueError(f"{stream_path.name}: missing parameter set NAL {required}")
    vps, sps, pps = (by_type[t][-1] for t in (32, 33, 34))
    info = parse_sps(sps)
    units = access_units(nals)
    if not units:
        raise ValueError(f"{stream_path.name}: no picture access units found")

    samples = bytearray()
    sizes: list[int] = []
    sync: list[int] = []
    for index, unit in enumerate(units, 1):
        sample = bytearray()
        for nal in unit:
            kind = nal_type(nal)
            if kind in (35, 36, 37):
                continue
            sample += len(nal).to_bytes(4, "big") + nal
            if kind in range(16, 22):
                sync.append(index)
        sizes.append(len(sample))
        samples += sample

    timescale = 10_000
    frame_duration = round(timescale / fps)
    media_duration = frame_duration * len(units)
    movie_duration = round(media_duration * 1000 / timescale)
    file_type = box(b"ftyp", b"iso6" + (1).to_bytes(4, "big") + b"iso6mp42hev1")
    mdat_header = struct.pack(">I4s", len(samples) + 8, b"mdat")
    chunk_offset = len(file_type) + 8

    mvhd_payload = (
        (0).to_bytes(4, "big") * 2 + (1000).to_bytes(4, "big")
        + movie_duration.to_bytes(4, "big") + (0x00010000).to_bytes(4, "big")
        + (0x0100).to_bytes(2, "big") + bytes(10)
        + bytes.fromhex("00010000000000000000000000010000000000000000000000010000000000000000000040000000")
        + bytes(24) + (2).to_bytes(4, "big")
    )
    mvhd = fullbox(b"mvhd", 0, 0, mvhd_payload)
    tkhd_payload = (
        (0).to_bytes(4, "big") * 2 + (1).to_bytes(4, "big") + bytes(4)
        + movie_duration.to_bytes(4, "big") + bytes(8)
        + (0).to_bytes(2, "big") + (0).to_bytes(2, "big") + (0).to_bytes(2, "big")
        + bytes(2)
        + bytes.fromhex("00010000000000000000000000010000000000000000000000010000000000000000000040000000")
        + (info["width"] << 16).to_bytes(4, "big") + (info["height"] << 16).to_bytes(4, "big")
    )
    tkhd = fullbox(b"tkhd", 0, 7, tkhd_payload)
    mdhd_payload = (
        (0).to_bytes(4, "big") * 2 + timescale.to_bytes(4, "big")
        + media_duration.to_bytes(4, "big") + bytes.fromhex("55c40000")
    )
    mdhd = fullbox(b"mdhd", 0, 0, mdhd_payload)
    hdlr = fullbox(b"hdlr", 0, 0, bytes(4) + b"vide" + bytes(12) + b"Camera\0")
    vmhd = fullbox(b"vmhd", 0, 1, bytes(8))
    url = fullbox(b"url ", 0, 1, b"")
    dref = fullbox(b"dref", 0, 0, (1).to_bytes(4, "big") + url)
    dinf = box(b"dinf", dref)

    compressor = bytes([0]) + bytes(31)
    visual_entry = (
        bytes(6) + (1).to_bytes(2, "big") + bytes(16)
        + info["width"].to_bytes(2, "big") + info["height"].to_bytes(2, "big")
        + (0x00480000).to_bytes(4, "big") * 2 + bytes(4)
        + (1).to_bytes(2, "big") + compressor + (0x0018).to_bytes(2, "big")
        + (0xFFFF).to_bytes(2, "big") + hvcc(sps, vps, pps, info)
    )
    stsd = fullbox(b"stsd", 0, 0, (1).to_bytes(4, "big") + box(b"hev1", visual_entry))
    stts_payload = (1).to_bytes(4, "big") + (len(units)).to_bytes(4, "big") + frame_duration.to_bytes(4, "big")
    stts = fullbox(b"stts", 0, 0, stts_payload)
    stsc_payload = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + len(units).to_bytes(4, "big") + (1).to_bytes(4, "big")
    stsc = fullbox(b"stsc", 0, 0, stsc_payload)
    stsz = fullbox(b"stsz", 0, 0, bytes(4) + len(sizes).to_bytes(4, "big") + b"".join(x.to_bytes(4, "big") for x in sizes))
    stco = fullbox(b"stco", 0, 0, (1).to_bytes(4, "big") + chunk_offset.to_bytes(4, "big"))
    stss = fullbox(b"stss", 0, 0, len(sync).to_bytes(4, "big") + b"".join(x.to_bytes(4, "big") for x in sync))
    stbl = box(b"stbl", stsd + stts + stsc + stsz + stco + stss)
    minf = box(b"minf", vmhd + dinf + stbl)
    mdia = box(b"mdia", mdhd + hdlr + minf)
    trak = box(b"trak", tkhd + mdia)
    moov = box(b"moov", mvhd + trak)
    output_path.write_bytes(file_type + mdat_header + samples + moov)
    return len(units), info


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fps", type=float, default=10.0, help="temporary playback rate; used only for decoding")
    args = parser.parse_args()
    count, info = make_mp4(args.input, args.output, args.fps)
    print(f"frames={count} resolution={info['width']}x{info['height']} profile={info['profile']} level={info['level']}")


if __name__ == "__main__":
    main()
