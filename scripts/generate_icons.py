"""Generate tray icons (idle/active/busy) and the exe icon.ico from primitives."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


ASSETS = Path(__file__).resolve().parents[1] / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)


COLORS = {
    "idle": (60, 130, 220, 255),
    "active": (220, 60, 60, 255),
    "busy": (220, 180, 60, 255),
}


def _draw_mic(size: int, accent: tuple[int, int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = size // 12
    d.ellipse((pad, pad, size - pad, size - pad), fill=accent)

    s = size
    cx = s // 2
    body_top, body_bot = int(s * 0.26), int(s * 0.58)
    body_w = int(s * 0.18)
    d.rounded_rectangle(
        (cx - body_w, body_top, cx + body_w, body_bot),
        radius=body_w,
        fill=(255, 255, 255, 235),
    )

    arc_pad = int(s * 0.24)
    d.arc(
        (arc_pad, int(s * 0.36), s - arc_pad, int(s * 0.74)),
        start=20,
        end=160,
        fill=(255, 255, 255, 235),
        width=max(2, s // 24),
    )

    stem_top = int(s * 0.65)
    stem_bot = int(s * 0.78)
    d.line((cx, stem_top, cx, stem_bot), fill=(255, 255, 255, 235), width=max(2, s // 22))
    base_w = int(s * 0.16)
    d.line(
        (cx - base_w, stem_bot, cx + base_w, stem_bot),
        fill=(255, 255, 255, 235),
        width=max(2, s // 22),
    )
    return img


def main() -> None:
    sizes_ico = [16, 24, 32, 48, 64, 128, 256]
    for state, color in COLORS.items():
        img = _draw_mic(256, color)
        img.save(ASSETS / f"icon_{state}.png")
        print(f"Wrote {ASSETS / f'icon_{state}.png'}")

    base = _draw_mic(256, COLORS["idle"])
    ico_imgs = [base.resize((s, s), Image.LANCZOS) for s in sizes_ico]
    ico_path = ASSETS / "icon.ico"
    ico_imgs[0].save(ico_path, format="ICO", sizes=[(s, s) for s in sizes_ico])
    print(f"Wrote {ico_path}")


if __name__ == "__main__":
    main()
