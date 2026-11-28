"""Platform sizes and their UI safe zones.

A safe zone is given as insets (top, right, bottom, left) in pixels at the preset's own size: the
platform draws its UI (profile header, buttons, captions, timestamps) over those bands, so text and
logos stay out of them. Templates add the insets to their margins, and `check` warns when a text box
still reaches into a band. Numbers follow each platform's published guidance where there is one and
are rounded up, so they err on the safe side.
"""
from __future__ import annotations

# label: (width, height, (top, right, bottom, left) or None, note)
PLATFORMS: dict[str, tuple[int, int, tuple[int, int, int, int] | None, str]] = {
    # Instagram / Facebook / TikTok vertical video and stories
    "story": (1080, 1920, (250, 0, 250, 0), "IG/FB story: profile row on top, reply bar at the bottom"),
    "reel": (1080, 1920, (220, 120, 420, 0), "IG reel: caption and audio row at the bottom, buttons on the right"),
    "tiktok": (1080, 1920, (160, 140, 480, 0), "TikTok: caption block at the bottom, action rail on the right"),
    # YouTube
    "thumb": (1280, 720, None, "YouTube thumbnail (keep the bottom-right timestamp corner clear)"),
    "yt-banner": (2560, 1440, (508, 507, 509, 507), "YouTube channel art: only the centre 1546x423 shows on every device"),
    # LINE
    "line-richmenu": (2500, 1686, None, "LINE rich menu, large (2x3 or 2x2 tap areas)"),
    "line-richmenu-compact": (2500, 843, None, "LINE rich menu, compact (1x3 tap areas)"),
    # marketplaces (Shopee / Lazada accept square product images; 1200 sits inside both ranges)
    "marketplace": (1200, 1200, None, "Shopee/Lazada product image"),
    # covers and headers
    "fb-cover": (1640, 624, None, "Facebook page cover (2x of 820x312)"),
    "x-header": (1500, 500, (0, 0, 120, 0), "X profile header: avatar overlaps the bottom-left on mobile"),
    "linkedin-banner": (1584, 396, None, "LinkedIn profile banner"),
    "linkedin-post": (1200, 627, None, "LinkedIn link/post image"),
    "pinterest": (1000, 1500, None, "Pinterest pin 2:3"),
    "email-header": (1200, 400, None, "E-mail header (600px wide at 2x)"),
}

# the YouTube timestamp sits in the bottom-right corner of every thumbnail
CORNER_BANDS: dict[str, list[tuple[float, float, float, float]]] = {
    "thumb": [(1280 - 230, 720 - 90, 230, 90)],
    "x-header": [(0, 500 - 120, 400, 120)],
}


def sizes() -> dict[str, tuple[int, int]]:
    return {k: (w, h) for k, (w, h, _, _) in PLATFORMS.items()}


def insets(label: str, W: int, H: int) -> tuple[float, float, float, float]:
    """Safe-zone insets for this size, scaled when the canvas is not the preset's own size."""
    p = PLATFORMS.get(label)
    if not p or not p[2]:
        return (0.0, 0.0, 0.0, 0.0)
    w0, h0, ins, _ = p
    t, r, b, left = ins
    sx, sy = W / w0, H / h0
    return (t * sy, r * sx, b * sy, left * sx)


def bands(label: str, W: int, H: int) -> list[tuple[float, float, float, float]]:
    """Rectangles (x, y, w, h) where platform UI covers the picture."""
    t, r, b, left = insets(label, W, H)
    out = []
    if t:
        out.append((0, 0, W, t))
    if b:
        out.append((0, H - b, W, b))
    if r:
        out.append((W - r, 0, r, H))
    if left:
        out.append((0, 0, left, H))
    p = PLATFORMS.get(label)
    if p:
        sx, sy = W / p[0], H / p[1]
        out += [(x * sx, y * sy, w * sx, h * sy) for x, y, w, h in CORNER_BANDS.get(label, [])]
    return out
