"""Generate Home Assistant brand icons and logos for esp32_ble_ota.

Produces 4x-supersampled PNGs in custom_components/esp32_ble_ota/brand/:
  - icon.png (256x256), icon@2x.png (512x512)
  - logo.png, logo@2x.png (light theme)
  - dark_logo.png, dark_logo@2x.png (dark theme)
"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "esp32_ble_ota"
    / "brand"
)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def draw_icon(size: int) -> Image.Image:
    """Draw a rounded blue badge with a crisp Bluetooth rune + OTA up-arrow."""
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    pad = int(s * 0.06)
    rad = int(s * 0.22)
    # Main blue rounded square (HA/Bluetooth palette)
    d.rounded_rectangle(
        (pad, pad, s - pad, s - pad),
        radius=rad,
        fill=(21, 101, 192, 255),
    )
    # Subtle lighter inner highlight ring
    inset = int(s * 0.095)
    d.rounded_rectangle(
        (inset, inset, s - inset, s - inset),
        radius=int(s * 0.19),
        outline=(66, 165, 245, 200),
        width=max(2, int(s * 0.018)),
    )

    # Bluetooth rune shifted slightly left to balance the OTA badge
    cx = int(s * 0.43)
    cy = int(s * 0.50)
    h = int(s * 0.28)
    w = int(s * 0.17)
    lw = max(4, int(s * 0.052))
    white = (255, 255, 255, 255)

    pts = [
        (cx - w, cy - int(h * 0.52)),
        (cx + w, cy + int(h * 0.52)),
        (cx, cy + h),
        (cx, cy - h),
        (cx + w, cy - int(h * 0.52)),
        (cx - w, cy + int(h * 0.52)),
    ]
    d.line(pts, fill=white, width=lw, joint="curve")
    for x, y in pts:
        r = lw // 2
        d.ellipse((x - r, y - r, x + r, y + r), fill=white)

    # Green-teal OTA upload circle badge in bottom-right corner
    bx = int(s * 0.72)
    by = int(s * 0.72)
    br = int(s * 0.20)
    # Dark border around badge for crisp separation
    d.ellipse(
        (bx - br - lw // 2, by - br - lw // 2, bx + br + lw // 2, by + br + lw // 2),
        fill=(21, 101, 192, 255),
    )
    d.ellipse((bx - br, by - br, bx + br, by + br), fill=(0, 172, 193, 255))

    # Upward arrow inside OTA badge
    aw = max(3, int(s * 0.036))
    ah = int(br * 0.52)
    head = int(br * 0.36)
    d.line([(bx, by + ah), (bx, by - ah)], fill=white, width=aw)
    d.line(
        [(bx - head, by - ah + head), (bx, by - ah), (bx + head, by - ah + head)],
        fill=white,
        width=aw,
        joint="curve",
    )
    for x, y in [
        (bx, by + ah),
        (bx, by - ah),
        (bx - head, by - ah + head),
        (bx + head, by - ah + head),
    ]:
        r = aw // 2
        d.ellipse((x - r, y - r, x + r, y + r), fill=white)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def draw_logo(height: int, dark: bool) -> Image.Image:
    """Draw wide logo: icon on the left + 'BLE OTA' wordmark on the right."""
    icon = draw_icon(height)
    font = _load_font(int(height * 0.42))
    text = "BLE OTA"
    tmp = Image.new("RGBA", (height * 4, height), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    bbox = td.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    gap = int(height * 0.14)
    total_w = height + gap + tw + int(height * 0.08)
    canvas = Image.new("RGBA", (total_w, height), (0, 0, 0, 0))
    canvas.alpha_composite(icon, (0, 0))

    d = ImageDraw.Draw(canvas)
    fg = (230, 235, 241, 255) if dark else (18, 24, 31, 255)
    ty = (height - th) // 2 - bbox[1]
    d.text((height + gap - bbox[0], ty), text, font=font, fill=fg)

    crop = canvas.getbbox()
    if crop:
        canvas = canvas.crop((0, 0, crop[2], height))
    return canvas


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    draw_icon(256).save(OUT_DIR / "icon.png")
    draw_icon(512).save(OUT_DIR / "icon@2x.png")
    draw_logo(256, dark=False).save(OUT_DIR / "logo.png")
    draw_logo(512, dark=False).save(OUT_DIR / "logo@2x.png")
    draw_logo(256, dark=True).save(OUT_DIR / "dark_logo.png")
    draw_logo(512, dark=True).save(OUT_DIR / "dark_logo@2x.png")
    for p in sorted(OUT_DIR.glob("*.png")):
        im = Image.open(p)
        print(f"Saved {p.name}: {im.size[0]}x{im.size[1]} ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
