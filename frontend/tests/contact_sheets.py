"""Build contact sheets from tests/audit/*.png (run after audit_screens.mjs). One sheet per theme and device."""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

here = Path(__file__).resolve().parent
audit = here / "audit"
names = json.loads((audit / "index.json").read_text())
font_path = "/mnt/skills/examples/canvas-design/canvas-fonts/InstrumentSans-Regular.ttf"
try:
    font = ImageFont.truetype(font_path, 22)
    title_font = ImageFont.truetype(font_path, 34)
except OSError:
    font = title_font = ImageFont.load_default()

for theme in ("light", "dark"):
    for device, (tw, th, cols) in {"desktop": (560, 350, 4), "phone": (240, 520, 8)}.items():
        group = [n for n in names if n.startswith(f"{theme}-{device}-")]
        if not group:
            continue
        rows = (len(group) + cols - 1) // cols
        pad, label_h = 24, 34
        sheet = Image.new("RGB", (pad + cols * (tw + pad), 80 + rows * (th + label_h + pad)), "#F6F4F6" if theme == "light" else "#141217")
        draw = ImageDraw.Draw(sheet)
        ink = "#18161C" if theme == "light" else "#F4F1F5"
        draw.text((pad, 24), f"OneChat design audit — {theme}, {device} ({len(group)} screens, mock data)", fill=ink, font=title_font)
        for i, name in enumerate(group):
            img = Image.open(audit / f"{name}.png").convert("RGB")
            crop_h = int(img.width * th / tw)                 # top of tall full-page shots, at the tile's aspect ratio
            img = img.crop((0, 0, img.width, min(img.height, crop_h)))
            img.thumbnail((tw, th), Image.LANCZOS)
            x = pad + (i % cols) * (tw + pad)
            y = 80 + (i // cols) * (th + label_h + pad)
            sheet.paste(img, (x, y + label_h))
            draw.rectangle((x - 1, y + label_h - 1, x + img.width, y + label_h + img.height), outline="#DEDAE0" if theme == "light" else "#3A3540")
            draw.text((x, y + 4), name.split(f"{device}-", 1)[1], fill=ink, font=font)
        target = here / f"audit-{theme}-{device}.png"
        sheet.save(target, optimize=True)
        print(target.name, sheet.size, file=sys.stderr)
