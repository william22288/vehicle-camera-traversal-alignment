"""Make review sheets for evenly spaced same-route visual anchors."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
FRAME_W, FRAME_H = 320, 240
LABEL_H = 22
SHEET_DIR = ROOT / ".work"
FONT_PATH = Path(r"C:\Windows\Fonts\arial.ttf")


def read_mapping(camera: str) -> list[dict[str, str]]:
    with (ROOT / f"mapping_{camera}.csv").open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def frame(folder: Path, index: int) -> Image.Image:
    path = folder / f"{index:06d}.jpg"
    with Image.open(path) as image:
        return image.convert("RGB").resize((FRAME_W, FRAME_H), Image.Resampling.LANCZOS)


def make_camera(camera: str) -> int:
    a_dir = ROOT / ".work" / f"runA_{camera}"
    b_dir = ROOT / ".work" / f"runB_{camera}"
    a_count = len(list(a_dir.glob("*.jpg")))
    b_count = len(list(b_dir.glob("*.jpg")))
    rows = read_mapping(camera)
    if len(rows) != a_count:
        raise ValueError(f"{camera}: mapping and decoded runA counts differ")
    anchors = np.rint(np.linspace(0, a_count - 1, 20)).astype(int).tolist()
    font = ImageFont.truetype(str(FONT_PATH), 13)
    SHEET_DIR.mkdir(parents=True, exist_ok=True)

    for page_number in range(4):
        selected_anchors = anchors[page_number * 5:(page_number + 1) * 5]
        sheet = Image.new("RGB", (6 * FRAME_W, 5 * (FRAME_H + LABEL_H)), "white")
        draw = ImageDraw.Draw(sheet)
        for row_number, a_index in enumerate(selected_anchors):
            mapping = rows[a_index]
            b_value = mapping["runB_frame"] or mapping["candidate_runB_frame"]
            if not b_value:
                raise ValueError(f"{camera}: visual anchor {a_index} has no candidate")
            b_index = int(b_value)
            offset_y = row_number * (FRAME_H + LABEL_H)
            draw.text((2, offset_y + 3), f"A {a_index}", fill="black", font=font)
            sheet.paste(frame(a_dir, a_index), (0, offset_y + LABEL_H))
            for col, candidate in enumerate(range(b_index - 2, b_index + 3), start=1):
                x = col * FRAME_W
                if 0 <= candidate < b_count:
                    label = f"B {candidate}" + (" *" if candidate == b_index else "")
                    draw.text((x + 2, offset_y + 3), label, fill="black", font=font)
                    sheet.paste(frame(b_dir, candidate), (x, offset_y + LABEL_H))
                else:
                    draw.text((x + 2, offset_y + 3), f"B {candidate} (out of range)", fill="black", font=font)
        destination = SHEET_DIR / f"audit_{camera}_{page_number + 1}.png"
        sheet.save(destination, optimize=True)
    return len(anchors)


def main() -> None:
    total = sum(make_camera(camera) for camera in ("cam0", "cam5"))
    print(f"created visual contact sheets for {total} evenly spaced runA anchors")


if __name__ == "__main__":
    main()
