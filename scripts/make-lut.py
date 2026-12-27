# /// script
# requires-python = ">=3.14"
# dependencies = ["numpy", "pillow"]
# ///
"""Builds the colour LUTs (64 tiles of 64x64, x=red, y=green, tile=blue). Usage: uv run --script scripts/make-lut.py deepzone|vividzone <output.png>"""

import sys
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from PIL import Image

type Floats = NDArray[np.float64]

M1 = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
M2 = np.array(
    [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]
)


def to_oklab(c: Floats) -> Floats:
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return np.cbrt(lin @ M1.T) @ M2.T


def to_srgb(lab: Floats) -> Floats:
    lin = np.clip((lab @ np.linalg.inv(M2).T) ** 3 @ np.linalg.inv(M1).T, 0, 1)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)


def smooth(x: Floats, a: float | Floats, b: float | Floats) -> Floats:
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def near(hue: Floats, centre: float, width: float) -> Floats:
    d = np.abs((hue - centre + 180) % 360 - 180)
    return smooth(width - d, 0, width)


@dataclass(frozen=True)
class Look:
    """One color style. The names ending in ``_c`` scale the chroma, and the others turn the hue in degrees."""

    curve: tuple[float, ...]
    chroma: float
    sky: float
    sky_c: float
    green: float
    green_c: float
    rust_c: float
    # The shift on the two color axes, for the shadows and for the highlights.
    teal: tuple[float, float]
    warm: tuple[float, float]


# Lightness curves in OKLab share an open toe and a soft shoulder below pure white.
CURVE_IN = np.array([0, 0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.0])
LOOKS = {
    # Immersive and realistic: calm colours, a clean sky, natural soil and brick.
    "deepzone": Look(
        curve=(0.02, 0.112, 0.206, 0.298, 0.388, 0.481, 0.577, 0.676, 0.773, 0.865, 0.945),
        chroma=0.92,
        sky=-22,
        sky_c=0.90,
        green=4,
        green_c=0.94,
        rust_c=1.06,
        teal=(-0.0050, -0.0075),
        warm=(0.0010, 0.0070),
    ),
    # Vivid: the same light with richer colours and a brighter image.
    "vividzone": Look(
        curve=(0.02, 0.110, 0.203, 0.300, 0.400, 0.504, 0.608, 0.710, 0.806, 0.892, 0.965),
        chroma=1.20,
        sky=-22,
        sky_c=1.02,
        green=8,
        green_c=1.06,
        rust_c=1.04,
        teal=(-0.0035, -0.0070),
        warm=(0.0010, 0.0060),
    ),
}


def curve(x: Floats, points: tuple[float, ...]) -> Floats:
    CURVE_OUT = np.array(points)
    h = np.diff(CURVE_IN)
    d = np.diff(CURVE_OUT) / h
    m = np.concatenate([[d[0]], 2 * d[:-1] * d[1:] / (d[:-1] + d[1:]), [d[-1]]])
    i = np.clip(np.searchsorted(CURVE_IN, x, side="right") - 1, 0, len(h) - 1)
    t = (x - CURVE_IN[i]) / h[i]

    return (
        (2 * t**3 - 3 * t**2 + 1) * CURVE_OUT[i]
        + (t**3 - 2 * t**2 + t) * h[i] * m[i]
        + (3 * t**2 - 2 * t**3) * CURVE_OUT[i + 1]
        + (t**3 - t**2) * h[i] * m[i + 1]
    )


def grade(c: Floats, look: str) -> Floats:
    k = LOOKS[look]
    lab = to_oklab(c)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    C = np.hypot(a, b)
    H = np.degrees(np.arctan2(b, a)) % 360
    colourful = smooth(C, 0.01, 0.05)
    blue, green, rust = near(H, 275, 45), near(H, 125, 45), near(H, 50, 38)
    H2 = H + colourful * (k.sky * blue + k.green * green)
    # Strong colours get less of a chroma boost, so that they do not clip.
    boost = 1 + (k.chroma - 1) * (1 - 0.6 * smooth(C, 0.10, 0.22)) if k.chroma > 1 else k.chroma
    C2 = (
        C * boost * (1 + colourful * ((k.sky_c - 1) * blue + (k.green_c - 1) * green + (k.rust_c - 1) * rust))
    )
    L2 = curve(np.clip(L, 0, 1), k.curve)
    h = np.radians(H2)
    # Split tone: cool shadows and slightly warm highlights. Both fade on strong colours, so that materials keep their own hue.
    calm = 1 - 0.75 * smooth(C, 0.02, 0.08)
    cool = smooth(L, 0.04, 0.20) * (1 - smooth(L, 0.38, 0.68)) * calm
    warm = smooth(L, 0.62, 0.95) * calm * (1 - blue * colourful)

    return to_srgb(
        np.stack(
            [
                L2,
                C2 * np.cos(h) + k.teal[0] * cool + k.warm[0] * warm,
                C2 * np.sin(h) + k.teal[1] * cool + k.warm[1] * warm,
            ],
            -1,
        )
    )


if __name__ == "__main__":
    n = np.arange(64) / 63
    g, bl, r = np.meshgrid(n, n, n, indexing="ij")
    out = np.round(grade(np.stack([r, g, bl], -1), sys.argv[1]) * 255).astype(np.uint8).reshape(64, 4096, 3)
    Image.fromarray(np.dstack([out, np.full((64, 4096), 255, np.uint8)]), "RGBA").save(
        sys.argv[2], optimize=True
    )
