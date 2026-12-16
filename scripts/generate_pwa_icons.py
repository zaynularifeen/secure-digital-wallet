"""Generate the installable-web-app icons used by the PWA manifest."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


def make_icon(size: int) -> Image.Image:
    scale = size / 512
    image = Image.new("RGBA", (size, size), (8, 13, 22, 255))
    draw = ImageDraw.Draw(image)

    # Subtle background rings.
    for radius, color in ((220, (22, 42, 62, 255)), (175, (16, 33, 50, 255))):
        box = (
            int((256 - radius) * scale), int((256 - radius) * scale),
            int((256 + radius) * scale), int((256 + radius) * scale),
        )
        draw.ellipse(box, outline=color, width=max(1, int(3 * scale)))

    # Shield silhouette.
    shield = [
        (256, 78), (374, 126), (374, 250),
        (350, 330), (300, 390), (256, 414),
        (212, 390), (162, 330), (138, 250), (138, 126),
    ]
    shield = [(int(x * scale), int(y * scale)) for x, y in shield]
    draw.polygon(shield, fill=(17, 38, 55, 255), outline=(54, 214, 195, 255), width=max(2, int(8 * scale)))

    # Check mark.
    check = [(205 * scale, 252 * scale), (240 * scale, 288 * scale), (312 * scale, 202 * scale)]
    check = [(int(x), int(y)) for x, y in check]
    draw.line(check, fill=(54, 214, 195, 255), width=max(3, int(20 * scale)), joint="curve")
    return image


def main() -> None:
    STATIC.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        path = STATIC / f"icon-{size}.png"
        make_icon(size).save(path)
        print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
