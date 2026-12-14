"""Build a compact, searchable four-page PDF report using only Python/Pillow."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageFont


ROOT = Path(__file__).resolve().parent
PAGE_W, PAGE_H = 612.0, 792.0
LEFT, RIGHT = 40.0, 572.0
CONTENT_W = RIGHT - LEFT
NAVY = (26, 53, 79)
INK = (36, 43, 51)
MUTED = (88, 99, 109)
GRID = (207, 216, 224)
PALE = (241, 245, 248)
FONT_REG = Path(r"C:\Windows\Fonts\arial.ttf")
FONT_BOLD = Path(r"C:\Windows\Fonts\arialbd.ttf")


class Page:
    def __init__(self, number: int):
        self.number = number
        self.commands: list[str] = []
        self.images: list[tuple[str, int, int, bytes]] = []

    @staticmethod
    def pdf_y(top: float) -> float:
        return PAGE_H - top

    @staticmethod
    def color(rgb: tuple[int, int, int]) -> str:
        return " ".join(f"{component / 255:.4f}" for component in rgb)

    def text(self, x: float, y: float, value: str, size: float = 8.5,
             bold: bool = False, color: tuple[int, int, int] = INK) -> None:
        font = "/F2" if bold else "/F1"
        raw = value.encode("ascii", errors="strict").hex().upper()
        self.commands.append(
            f"BT {self.color(color)} rg {font} {size:.2f} Tf 1 0 0 1 {x:.2f} {self.pdf_y(y + size):.2f} Tm <{raw}> Tj ET"
        )

    def rect(self, x: float, y: float, w: float, h: float,
             fill: tuple[int, int, int] | None = None,
             stroke: tuple[int, int, int] | None = None, line_w: float = 0.5) -> None:
        pdf_y = PAGE_H - y - h
        if fill:
            self.commands.append(f"{self.color(fill)} rg {x:.2f} {pdf_y:.2f} {w:.2f} {h:.2f} re f")
        if stroke:
            self.commands.append(
                f"{self.color(stroke)} RG {line_w:.2f} w {x:.2f} {pdf_y:.2f} {w:.2f} {h:.2f} re S"
            )

    def line(self, x1: float, y1: float, x2: float, y2: float,
             color: tuple[int, int, int] = GRID, line_w: float = 0.5) -> None:
        self.commands.append(
            f"{self.color(color)} RG {line_w:.2f} w {x1:.2f} {self.pdf_y(y1):.2f} m {x2:.2f} {self.pdf_y(y2):.2f} l S"
        )

    def image(self, path: Path, x: float, y: float, w: float, h: float) -> None:
        name = f"Im{len(self.images) + 1}"
        with Image.open(path) as image:
            rgb = image.convert("RGB")
            import io

            output = io.BytesIO()
            rgb.save(output, format="JPEG", quality=91, optimize=True)
            self.images.append((name, rgb.width, rgb.height, output.getvalue()))
        self.commands.append(
            f"q {w:.2f} 0 0 {h:.2f} {x:.2f} {PAGE_H-y-h:.2f} cm /{name} Do Q"
        )

    def footer(self) -> None:
        self.line(LEFT, 765, RIGHT, 765, GRID, 0.45)
        self.text(LEFT, 772, "Vehicle camera traversal alignment  |  12 December 2026", 7.0, color=MUTED)
        self.text(RIGHT - 12, 772, str(self.number), 7.0, color=MUTED)


def metrics_font(size: float, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_BOLD if bold else FONT_REG), max(8, round(size * 4 / 3)))


def wrap(text: str, width_pt: float, size: float, bold: bool = False) -> list[str]:
    font = metrics_font(size, bold)
    max_px = width_pt * 4 / 3
    lines: list[str] = []
    for source_line in text.split("\n"):
        words = source_line.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            proposal = f"{current} {word}"
            if font.getlength(proposal) <= max_px:
                current = proposal
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def paragraph(page: Page, y: float, text: str, size: float = 8.4,
              width: float = CONTENT_W, x: float = LEFT, color: tuple[int, int, int] = INK,
              leading: float | None = None, bold: bool = False, after: float = 5) -> float:
    line_h = leading or size * 1.28
    lines = wrap(text, width, size, bold)
    for line in lines:
        page.text(x, y, line, size, bold, color)
        y += line_h
    return y + after


def section(page: Page, y: float, title: str, level: int = 1) -> float:
    size = 12 if level == 1 else 9.7
    y += 4 if level == 1 else 2
    page.text(LEFT, y, title, size, True, NAVY)
    y += size + (4 if level == 1 else 2)
    return y


def table(page: Page, y: float, columns: list[tuple[str, float]], rows: Iterable[list[str]],
          font_size: float = 7.2, header_size: float = 7.2) -> float:
    widths = [column[1] for column in columns]
    if not math.isclose(sum(widths), CONTENT_W, abs_tol=0.5):
        raise ValueError("table column widths must fill the content width")
    cell_pad_x, cell_pad_y = 5.0, 4.0
    line_h = font_size * 1.22

    def draw_row(values: list[str], header: bool, fill: tuple[int, int, int] | None) -> float:
        nonlocal y
        size = header_size if header else font_size
        wrapped = [wrap(value, width - 2 * cell_pad_x, size, header) for value, width in zip(values, widths)]
        height = max((len(lines) for lines in wrapped), default=1) * (size * 1.2) + 2 * cell_pad_y
        page.rect(LEFT, y, CONTENT_W, height, fill=fill, stroke=GRID, line_w=0.4)
        x = LEFT
        for index, (lines, width) in enumerate(zip(wrapped, widths)):
            if index:
                page.line(x, y, x, y + height, GRID, 0.35)
            for line_index, line in enumerate(lines):
                page.text(x + cell_pad_x, y + cell_pad_y + line_index * (size * 1.2), line,
                          size, header, (255, 255, 255) if header else INK)
            x += width
        y += height
        return height

    draw_row([column[0] for column in columns], True, NAVY)
    for index, row in enumerate(rows):
        draw_row(row, False, PALE if index % 2 == 1 else (255, 255, 255))
    return y + 4


def make_page_one() -> Page:
    page = Page(1)
    y = 28
    page.text(LEFT, y, "Same route, different traversals", 19, True, NAVY)
    y += 24
    page.text(LEFT, y, "Vehicle camera alignment  |  Findings and limitations", 10, False, MUTED)
    y += 22
    y = section(page, y, "Result")
    y = paragraph(page, y,
        "A monotonic, same-camera visual correspondence is provided. The combined CSV covers 5,348 runA picture slots: 5,327 accepted matches, 19 low-confidence abstentions, and 2 source pictures not emitted by the decoder. Empty runB_frame means no match is asserted. Confidence is a ranking score, not a probability.")
    y = paragraph(page, y,
        "The SHA-256 manifest identifies unsuffixed exports as runA (February 2025) and files marked (1) as runB (April 2024). Timestamp files are identical across cameras within each run.", size=8.0, color=MUTED)

    y = section(page, y, "1. Recording characterization")
    y = paragraph(page, y,
        "Filesystem sizes are measured. All SPSs declare 1440 x 1080, Main profile, 8-bit 4:2:0; VUI declares 10 fps. Picture counts are parsed access units (AUs) and images actually emitted by Windows Media Foundation.", size=8.0)
    y = table(page, y,
        [("Run / cam", 84), ("File size", 132), ("SPS resolution", 100), ("Parsed AUs / decoded images", 216)],
        [
            ["runA / cam0", "128,974,848 B\n123.00 MiB", "1440 x 1080", "2,674 / 2,673"],
            ["runA / cam5", "121,896,960 B\n116.25 MiB", "1440 x 1080", "2,674 / 2,673"],
            ["runB / cam0", "69,992,448 B\n66.75 MiB", "1440 x 1080", "2,622 / 2,621"],
            ["runB / cam5", "63,963,136 B\n61.00 MiB", "1440 x 1080", "2,615 / 2,613"],
        ], font_size=7.1, header_size=7.0)

    y = table(page, y,
        [("Run", 48), ("Timestamp rows", 76), ("Capture window (MYT, UTC+08)", 183), ("Span", 65), ("VUI nominal / measured timestamp cadence", 160)],
        [
            ["runB", "2,663 / cam", "13 Apr 2024\n17:12:41.985-17:17:08.477", "266.492 s", "10.000 / 9.989 fps"],
            ["runA", "2,695 / cam", "28 Feb 2025\n14:24:09.580-14:28:39.174", "269.595 s", "10.000 / 9.993 fps"],
        ], font_size=6.9, header_size=6.8)
    y = paragraph(page, y,
        "Measured timestamp cadence = (rows - 1) / endpoint span; it is not proven per-picture video PTS. Timestamp lines exceed parsed pictures by 21 for runA and 41 (cam0) / 48 (cam5) for runB, so row i is not video frame i. If the video spans the full window, AU density is inferred at 9.919 fps (runA), 9.839 (runB cam0), and 9.813 (runB cam5). The filename _20_ is not a rate measurement.", size=7.55, leading=9.35)

    y = paragraph(page, y, "Consecutive timestamp intervals (nanoseconds differenced, then converted to milliseconds):", size=7.7, after=2)
    y = table(page, y,
        [("Run", 42), ("Mean", 54), ("Min", 54), ("P05", 54), ("Median", 59), ("P95", 54), ("Max", 62), ("Gaps >1.5x median", 153)],
        [
            ["runB", "100.110", "87.159", "95.069", "100.017", "104.884", "396.887", "1"],
            ["runA", "100.072", "88.829", "95.526", "99.947", "104.605", "300.823", "1"],
        ], font_size=7.0, header_size=6.9)
    y = paragraph(page, y,
        "One long gap occurs in each run (about 397 ms and 301 ms); it may reflect a capture gap or delayed timestamp, but these files do not establish cause. Interval statistics describe timestamp rows, not a repaired video timeline.", size=7.65, leading=9.3)
    if y > 752:
        raise ValueError(f"page 1 content overflow: {y:.1f}")
    page.footer()
    return page


def make_page_two() -> Page:
    page = Page(2)
    y = 32
    y = section(page, y, "2. Frame correspondence")
    y = section(page, y, "Representation and constrained search", level=2)
    y = paragraph(page, y,
        "I compared cam0 only with cam0, and cam5 only with cam5. Each decoded image is converted to grayscale and resized. A brightness-normalized low-resolution luminance grid captures layout; a spatial histogram of oriented gradients (HOG) captures edges and shape. Their normalized concatenation tolerates some exposure change while retaining roads, buildings, trees, and other structure.")
    y = paragraph(page, y,
        "For each camera, I calculated pairwise cosine similarity, found a global dynamic-time-warping (DTW) path, then refined candidates within an eight-frame corridor using Viterbi. The runB index stays nondecreasing; transitions allow repeats or skips up to three frames per runA frame. This preserves route order while allowing speed variation. The global path is anchored near both sequence ends, so repeated scenery can still mislead it.")
    y = paragraph(page, y,
        "A fixed offset or timestamp-only join fails because pace changes and timestamp rows do not correspond one-for-one to coded pictures. Independent nearest neighbors can jump between repeated buildings or trees. Sparse keypoint matching was not primary: wet glass, traffic, and exposure changes reduce stable local correspondences. The descriptor plus route-order constraint is inspectable and can abstain.")
    y = paragraph(page, y,
        "The heuristic score combines appearance similarity (62%), margin over candidates more than two frames away (23%), and agreement with the coarse DTW path (15%). Below 0.65 confidence or 0.12 similarity, runB_frame is blank and the candidate is diagnostic only. The score is not calibrated as a probability.", size=8.0)
    chart = ROOT / "alignment_overview.png"
    page.image(chart, LEFT + 4, y + 2, CONTENT_W - 8, 230)
    y += 240
    y = paragraph(page, y,
        "Offset drift (runB index - runA index) makes the non-constant mapping visible; crosses are withheld candidates. Of decoded runA images, cam0 accepted 2,667/2,673 (median score 0.850), cam5 2,660/2,673 (median 0.793). Accepted offsets range -111 to +18 frames for cam0 and -110 to +20 for cam5.", size=7.9, leading=9.8, after=2)
    if y > 752:
        raise ValueError(f"page 2 content overflow: {y:.1f}")
    page.footer()
    return page


def make_page_three() -> Page:
    page = Page(3)
    y = 34
    y = section(page, y, "3. Accuracy and failure cases")
    y = paragraph(page, y,
        "I visually audited 40 evenly spaced anchors (20 per camera). For each runA anchor, I checked the selected runB candidate and neighboring plus/minus 2 decoded frames. All 40/40 showed the same route location in that window; 0/40 had a gross route-segment error. The anchor list and contact sheets are included as validation_anchor_audit.csv and visual_audit/.", size=9.0, leading=11.5)
    y = paragraph(page, y,
        "This is location-level visual ground truth, not a surveyed landmark or exact-pair label. It supports route association within a small temporal neighborhood; it does not measure exact nearest-frame accuracy, provide a confidence interval, or establish that all 5,327 accepted pairs are correct. The 99.6% accepted share is coverage after a heuristic cutoff, not accuracy.", size=8.7, leading=11.1)
    y = section(page, y, "Where the mapping is weakest", level=2)
    y = paragraph(page, y,
        "- Passing or parked vehicles can hide stable landmarks.\n- Lens droplets, glare, dark shadows, and exposure changes weaken appearance similarity.\n- Housing and trees repeat near the route return; the monotonic path can still choose the wrong local view.\n- Cam5 has a lower median similarity and more low-confidence frames than cam0.", size=8.5, leading=11.4)
    y = paragraph(page, y,
        "The cutoff withheld 6 decoded cam0 frames and 13 decoded cam5 frames. Keep them unmatched unless a person reviews each against its local frame neighborhood. A high score does not eliminate the risk of a locally wrong choice through a repeated-looking segment.", size=8.5, leading=11.0)

    y = section(page, y, "Source and indexing limits", level=2)
    y = paragraph(page, y,
        "The parser found 2,674 runA picture AUs per camera, but Windows Media Foundation emitted 2,673 images. It emitted 2,621 runB cam0 images from 2,622 AUs and 2,613 cam5 images from 2,615 AUs. The CSV adds one unresolved runA picture slot per camera with a blank match. Decoder-missing runB pictures cannot be selected.", size=8.5, leading=11.0)
    y = paragraph(page, y,
        "For emitted pictures, frame indices are zero-based decoder output order. The files contain no source picture IDs or per-picture presentation timestamps, so timestamp-file lines cannot be joined to decoded frames. The unresolved runA slots are bookkeeping placeholders, not proven original IDs. The temporary MP4 wrapper used a declared 10 fps only to enable decoding; this does not restore capture timing.", size=8.5, leading=11.0)

    y = section(page, y, "What the count means", level=2)
    y = paragraph(page, y,
        "The mapping has 5,327 accepted pairs, 19 confidence-based abstentions, and 2 undecoded runA slots (21 blank runB_frame cells in total). The high accepted share is a coverage statistic. It should not be presented as frame-level precision.", size=8.5, leading=11.0)
    if y > 752:
        raise ValueError(f"page 3 content overflow: {y:.1f}")
    page.footer()
    return page


def make_page_four() -> Page:
    page = Page(4)
    y = 34
    y = section(page, y, "4. Data-preparation policy")
    y = paragraph(page, y,
        "For paired cross-traversal evaluation, keep a pair only when both images were decoded, status is matched, the heuristic score is at least 0.80, and visual quality review finds usable route content. This is a conservative screening rule, not a calibrated error guarantee.", size=9.0, leading=11.4)
    y = paragraph(page, y,
        "- Review the 0.65-0.80 band manually before assigning pair labels.\n- Keep low scores, abstentions, unresolved decoder slots, severe occlusions, and blur out of paired labels.\n- A usable unmatched image may remain as a standalone sample, with no cross-run pair label.\n- Split evaluation by traversal/session rather than adjacent frames; neighboring pictures are highly correlated.", size=8.7, leading=11.8)
    y = section(page, y, "Attach to every retained image or pair", level=2)
    y = paragraph(page, y,
        "- Run ID, camera ID, source-video SHA-256, timestamp-file SHA-256, decoder output index, and index basis.\n- Match status, counterpart index or null, heuristic score, raw similarity, local margin, algorithm version, and thresholds.\n- Decoder, image dimensions, pixel format, decode status, and gap, occlusion, and manual-review flags.\n- Timestamp only when its relationship to that decoded picture is established; otherwise set null and timestamp_join_status=unresolved_count_mismatch.", size=8.6, leading=11.8)
    y = section(page, y, "Steps used to produce the deliverables", level=2)
    y = paragraph(page, y,
        "1. Matched the supplied files to runA/runB using SHA256SUMS.txt; checked the per-camera timestamp files.\n2. Parsed HEVC SPS/VUI, dimensions, picture access units, and filesystem sizes; differenced nanosecond timestamps for cadence and interval statistics.\n3. Wrapped the elementary streams in temporary 10 fps MP4 files for Windows Media Foundation decoding, without re-encoding the pictures.\n4. Extracted same-camera image signatures, applied global monotonic DTW and local Viterbi refinement, and blanked low-confidence matches.\n5. Combined camera mappings, checked contiguous runA coverage and nondecreasing candidates, made 40 audit anchors, and generated the drift figure and PDF.", size=8.5, leading=11.2)
    y = section(page, y, "Files and reproduction", level=2)
    y = paragraph(page, y,
        "mapping_runA_to_runB.csv is the requested 5,348-row combined mapping. recording_characterization.csv contains exact measurements. validation_anchor_audit.csv and visual_audit/ preserve the visual audit evidence. alignment_overview.png shows offset drift. README.md documents commands, dependencies, schemas, index semantics, and known count mismatches; report.md is the editable report source. No external route ground truth was used.", size=8.5, leading=11.0)
    if y > 752:
        raise ValueError(f"page 4 content overflow: {y:.1f}")
    page.footer()
    return page


def build_pdf(pages: list[Page], output_path: Path) -> None:
    objects: list[bytes] = []

    def add_object(data: bytes) -> int:
        objects.append(data)
        return len(objects)

    catalog_id = add_object(b"")
    pages_id = add_object(b"")
    regular_id = add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    bold_id = add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    page_ids: list[int] = []
    for page in pages:
        image_refs: list[tuple[str, int]] = []
        for name, width, height, jpeg in page.images:
            stream = (f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
                      f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                      f"/Length {len(jpeg)} >>\nstream\n").encode("ascii") + jpeg + b"\nendstream"
            image_refs.append((name, add_object(stream)))
        content = "\n".join(page.commands).encode("ascii")
        content_id = add_object(
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream"
        )
        xobjects = " ".join(f"/{name} {obj} 0 R" for name, obj in image_refs)
        resources = f"<< /Font << /F1 {regular_id} 0 R /F2 {bold_id} 0 R >>"
        if xobjects:
            resources += f" /XObject << {xobjects} >>"
        resources += " >>"
        page_obj = (
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] "
            f"/Resources {resources} /Contents {content_id} 0 R >>"
        ).encode("ascii")
        page_ids.append(add_object(page_obj))

    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    info_id = add_object(
        b"<< /Title (Same route, different traversals) /Author (Vehicle camera traversal alignment) "
        b"/Subject (Frame correspondence and recording characterization) >>"
    )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{index} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref_at = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    output += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        output += f"{offset:010d} 00000 n \n".encode("ascii")
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R /Info {info_id} 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode("ascii")
    output_path.write_bytes(output)


def main() -> None:
    pages = [make_page_one(), make_page_two(), make_page_three(), make_page_four()]
    build_pdf(pages, ROOT / "report.pdf")
    print(f"wrote four-page searchable report: {ROOT / 'report.pdf'}")


if __name__ == "__main__":
    main()
