"""Draws the playback screen's page dot (resources/skins/Default/media/incipit-dot.png): a white circle on a
transparent square, smooth at the edge. The screen tints it (the shown page in the skin's highlight colour, the
others dim), so the dots need no font with these characters.

    python tools/make_dot.py
"""

import os

from PIL import Image, ImageDraw

SIZE = 64  # drawn four times as large, then scaled down for a smooth edge
TARGET = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "skins", "Default",
                      "media", "incipit-dot.png")


def main() -> None:
    large = Image.new("RGBA", (4 * SIZE, 4 * SIZE), (255, 255, 255, 0))
    ImageDraw.Draw(large).ellipse((4, 4, 4 * SIZE - 5, 4 * SIZE - 5), fill=(255, 255, 255, 255))
    large.resize((SIZE, SIZE), Image.LANCZOS).save(TARGET, optimize=True)
    print(f"wrote {TARGET}")


if __name__ == "__main__":
    main()
