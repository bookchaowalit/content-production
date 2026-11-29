"""Picture handling for templates: focal-point crops, background removal, soft shadows.

- `focus_point` finds where the subject is: faces first (OpenCV Haar cascade), otherwise the centre
  of edge energy, pulled a little toward the middle so a busy corner does not win.
- `crop_to` cuts a picture to a box's aspect ratio around that point, so a face or a product is
  not sliced off the way a plain centred `slice` crop would.
- `cutout` removes the background with rembg (isnet-general-use, CPU), cached by file hash.
- `with_shadow` puts a soft drop shadow under a transparent cut-out.
"""
from __future__ import annotations

import base64
import hashlib
import io
from functools import cache
from pathlib import Path

CACHE = Path.home() / ".cache" / "art-cli"


def _open(path: str):
    from PIL import Image, ImageOps

    return ImageOps.exif_transpose(Image.open(Path(path).expanduser()))


def _digest(path: str) -> str:
    return hashlib.sha256(Path(path).expanduser().read_bytes()).hexdigest()[:20]


@cache
def focus_point(path: str) -> tuple[float, float]:
    """(x, y) as fractions of the picture: faces first, then where the detail is."""
    import numpy as np

    im = _open(path).convert("RGB")
    small = im.copy()
    small.thumbnail((640, 640))
    g = np.asarray(small.convert("L"), dtype=np.float32)
    h, w = g.shape
    try:
        import cv2

        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = cascade.detectMultiScale(g.astype(np.uint8), scaleFactor=1.1, minNeighbors=6, minSize=(w // 20, w // 20))
        if len(faces):
            x0 = min(f[0] for f in faces); y0 = min(f[1] for f in faces)
            x1 = max(f[0] + f[2] for f in faces); y1 = max(f[1] + f[3] for f in faces)
            # eyes sit a little above the face box centre; keep head room
            return ((x0 + x1) / 2 / w, (y0 + (y1 - y0) * 0.4) / h)
    except Exception as e:  # noqa: BLE001  OpenCV missing or the cascade failed: fall back to edge energy
        _ = e
    gx = np.abs(np.diff(g, axis=1, prepend=g[:, :1]))
    gy = np.abs(np.diff(g, axis=0, prepend=g[:1, :]))
    e = (gx + gy) ** 2
    total = float(e.sum())
    if total <= 0:
        return (0.5, 0.5)
    ys, xs = np.mgrid[0:h, 0:w]
    cx, cy = float((e * xs).sum() / total) / w, float((e * ys).sum() / total) / h
    return (0.5 + (cx - 0.5) * 0.7, 0.5 + (cy - 0.5) * 0.7)


def parse_focus(spec, path: str) -> tuple[float, float]:
    named = {"center": (0.5, 0.5), "top": (0.5, 0.0), "bottom": (0.5, 1.0), "left": (0.0, 0.5), "right": (1.0, 0.5)}
    if spec in (None, "", "auto"):
        return focus_point(path)
    if isinstance(spec, str) and spec in named:
        return named[spec]
    try:
        x, y = (float(v) for v in (spec if isinstance(spec, list | tuple) else str(spec).split(",")))
    except ValueError:
        raise SystemExit(f"focus {spec!r}: use auto, center, top, bottom, left, right or 'x,y' fractions") from None
    return (min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0))


def crop_to(path: str, w: float, h: float, focus=None, max_side: int = 2400):
    """The picture cut to the w:h aspect around the focus, at most max_side on its long edge."""
    im = _open(path)
    fx, fy = parse_focus(focus, path)
    W, H = im.size
    want = w / h
    if W / H > want:  # too wide: cut the sides
        cw, ch = round(H * want), H
    else:
        cw, ch = W, round(W / want)
    left = min(max(round(fx * W - cw / 2), 0), W - cw)
    top = min(max(round(fy * H - ch / 2), 0), H - ch)
    out = im.crop((left, top, left + cw, top + ch))
    scale = min(1.0, max_side / max(cw, ch), max(w, h) * 1.0 / max(cw, ch) if max(w, h) > 0 else 1.0)
    if scale < 1:
        out = out.resize((max(1, round(cw * scale)), max(1, round(ch * scale))))
    return out


def to_uri(im) -> str:
    buf = io.BytesIO()
    if "transparency" in im.info and im.mode not in ("RGBA", "LA", "P"):  # keyed transparency (RGB/L + tRNS)
        im = im.convert("RGBA")
    if im.mode in ("RGBA", "LA", "P"):
        im.save(buf, "PNG", optimize=True)
        mime = "image/png"
    else:
        im.convert("RGB").save(buf, "JPEG", quality=92)
        mime = "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(buf.getvalue()).decode()}"


def image_uri(d: dict, w: float, h: float, key: str = "image") -> str:
    """Data URI of d[key] cut to a w x h box around d['focus'] (auto: faces, then detail)."""
    return to_uri(crop_to(d[key], w, h, d.get("focus")))


def cutout(path: str):
    """RGBA picture with the background removed (rembg isnet-general-use on CPU), trimmed to the subject."""
    from PIL import Image

    src = _open(path)
    rgba = src.convert("RGBA") if src.mode in ("RGBA", "LA", "PA") or "transparency" in src.info else None
    if rgba is not None and rgba.getchannel("A").getextrema()[0] < 250:  # already transparent (RGBA, LA, P+tRNS): keep it
        im = rgba
    else:
        CACHE.mkdir(parents=True, exist_ok=True)
        cached = CACHE / f"cutout-{_digest(path)}.png"
        if cached.exists():
            im = Image.open(cached)
        else:
            from rembg import new_session, remove

            session = new_session("isnet-general-use", providers=["CPUExecutionProvider"])
            im = remove(src.convert("RGB"), session=session)
            im.save(cached)
    box = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    return im.crop(box) if box else im


def with_shadow(im, blur: float = 0.04, offset: tuple[float, float] = (0.0, 0.035), opacity: float = 0.35):
    """The cut-out on a transparent canvas with a soft shadow below it (sizes as shares of its height)."""
    from PIL import Image, ImageFilter

    w, h = im.size
    r = max(1, round(h * blur))
    dx, dy = round(w * offset[0]), round(h * offset[1])
    pad = r * 3 + max(abs(dx), abs(dy))
    canvas = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    alpha = im.getchannel("A").point(lambda a: round(a * opacity))
    shade = Image.new("RGBA", im.size, (0, 0, 0, 255))
    shade.putalpha(alpha)
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    layer.paste(shade, (pad + dx, pad + dy))  # no mask: shade's alpha already carries the opacity
    canvas = Image.alpha_composite(canvas, layer.filter(ImageFilter.GaussianBlur(r)))
    canvas.alpha_composite(im, (pad, pad))
    return canvas
