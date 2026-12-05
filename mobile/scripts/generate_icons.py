"""Generate Android launcher icons for the minimal shell from the web app's maskable icon."""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT.parent / "web" / "public" / "icons" / "icon-maskable-512.png"
RES = ROOT / "res"

DENSITIES = {
    "mdpi": 1,
    "hdpi": 1.5,
    "xhdpi": 2,
    "xxhdpi": 3,
    "xxxhdpi": 4,
}
LEGACY_DP = 48
ADAPTIVE_DP = 108


def resize(img: Image.Image, size: int) -> Image.Image:
    return img.resize((size, size), Image.LANCZOS)


def circular(img: Image.Image) -> Image.Image:
    size = img.size[0]
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    out = img.copy()
    out.putalpha(mask)
    return out


def main() -> None:
    src = Image.open(SOURCE).convert("RGBA")
    background = "#%02x%02x%02x" % src.getpixel((8, 8))[:3]

    (RES / "values").mkdir(parents=True, exist_ok=True)
    (RES / "values" / "colors.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        f'    <color name="ic_launcher_background">{background}</color>\n'
        "</resources>\n",
        encoding="utf-8",
    )

    for name, scale in DENSITIES.items():
        out_dir = RES / f"mipmap-{name}"
        out_dir.mkdir(parents=True, exist_ok=True)
        legacy = resize(src, round(LEGACY_DP * scale))
        legacy.save(out_dir / "ic_launcher.png")
        circular(legacy).save(out_dir / "ic_launcher_round.png")
        # The maskable source already keeps the logo inside the adaptive safe zone.
        resize(src, round(ADAPTIVE_DP * scale)).save(out_dir / "ic_launcher_foreground.png")

    adaptive_dir = RES / "mipmap-anydpi-v26"
    adaptive_dir.mkdir(parents=True, exist_ok=True)
    (adaptive_dir / "ic_launcher.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@color/ic_launcher_background" />\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n'
        "</adaptive-icon>\n",
        encoding="utf-8",
    )
    (adaptive_dir / "ic_launcher_round.xml").write_text(
        (adaptive_dir / "ic_launcher.xml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    print(f"icons generated (background {background})")


if __name__ == "__main__":
    main()