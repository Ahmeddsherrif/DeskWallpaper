"""The one app icon: used for the tray, the window, and the exe (build.bat writes DeskWallpaper.ico)."""
import os
import sys

from PIL import Image, ImageDraw


def make_tray_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 8, 60, 46), 6, fill=(30, 30, 30, 255), outline=(255, 255, 255, 255), width=3)
    d.rectangle((10, 14, 54, 40), fill=(0, 120, 215, 255))
    d.rectangle((26, 46, 38, 54), fill=(255, 255, 255, 255))
    d.rectangle((18, 54, 46, 58), fill=(255, 255, 255, 255))
    return img


def write_ico(path):
    """Same drawing as the tray icon, rendered crisply at every size Windows asks for."""
    base = make_tray_image().resize((256, 256), Image.NEAREST)
    base.save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "DeskWallpaper.ico")
    write_ico(out)
    print("Wrote", out)
