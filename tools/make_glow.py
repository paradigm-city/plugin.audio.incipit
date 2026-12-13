"""Draws the playback screen's light layers (resources/skins/Default/media), white on transparent, tinted by the
screen ("Colour / fill animation" in Settings > Screen):

- incipit-glow.png: a soft light from the top left corner, fading out across the window ("Gradient fill with a glow").
- incipit-sheen.png: a faint diagonal band of light ("Sheen").

Both are stretched to the window, so they are drawn at about its shape (600 x 560) and kept small.

    python tools/make_glow.py
"""

import math
import os

from PIL import Image

WIDTH, HEIGHT = 300, 280
MEDIA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "skins", "Default",
                     "media")


def glow() -> Image.Image:
    """Full white at the corner, gone at about 80 % of the diagonal, falling off smoothly."""
    image = Image.new("RGBA", (WIDTH, HEIGHT), (255, 255, 255, 0))
    reach = 0.8 * math.hypot(WIDTH, HEIGHT)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            share = max(0.0, 1.0 - math.hypot(x, y) / reach)
            image.putpixel((x, y), (255, 255, 255, round(255 * share ** 2.2)))
    return image


def sheen() -> Image.Image:
    """A band across the window at about 25 degrees from upright, brightest in its middle (alpha 40 of 255)."""
    image = Image.new("RGBA", (WIDTH, HEIGHT), (255, 255, 255, 0))
    angle = math.radians(25)
    across = math.cos(angle), -math.sin(angle)
    middle = (WIDTH / 2) * across[0] + (HEIGHT / 2) * across[1]
    half = 0.22 * WIDTH
    for y in range(HEIGHT):
        for x in range(WIDTH):
            distance = abs(x * across[0] + y * across[1] - middle) / half
            share = max(0.0, 1.0 - distance)
            image.putpixel((x, y), (255, 255, 255, round(40 * (0.5 - 0.5 * math.cos(math.pi * share)))))
    return image


def main() -> None:
    for name, draw in (("incipit-glow.png", glow), ("incipit-sheen.png", sheen)):
        target = os.path.join(MEDIA, name)
        draw().save(target, optimize=True)
        print(f"wrote {target}")


if __name__ == "__main__":
    main()
