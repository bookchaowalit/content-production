"""Content layouts: quote, stat, list, price, compare, event, product and device.

They share one frame (brand gradient, logo, footer, platform safe zones, carousel page marks) and
one rule: every block is built at a scale, measured, and rebuilt smaller until it fits its room,
so long Thai copy shrinks before anything leaves the canvas. Each text element sits in its own
`<g id="txt-...">` group (no nesting), so the contrast check can render the picture without it.
"""
from __future__ import annotations

import itertools

from . import templates as T
from .imaging import crop_to, cutout, image_uri, to_uri, with_shadow

_ids = itertools.count(1)
# tall formats have room to spare: grow up to 170 % before shrinking (fit() still caps width)
SCALES = (1.7, 1.55, 1.45, 1.35, 1.25, 1.15, 1.07, 1.0, 0.92, 0.85, 0.78, 0.72, 0.66, 0.6, 0.54)


def _ratio(a: str, b: str) -> float:
    def lum(h: str) -> float:
        out = []
        for i in (1, 3, 5):
            v = int(h[i:i + 2], 16) / 255
            out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _uid(prefix: str) -> str:
    return f"{prefix}{next(_ids)}"


# ------------------------------------------------------------------ frame
class Frame:
    """Background, margins and the rectangle the content may use."""

    def __init__(self, d: dict, b: dict, W: int, H: int, pad_k: float = 0.08, plain: bool = False):
        self.d, self.b, self.W, self.H = d, b, W, H
        self.c, self.u = b["colors"], T.unit(d, W, H)
        self.pad = self.u * pad_k
        self.fh, self.fb = b["fonts"]["heading"], b["fonts"]["body"]
        self.landscape = W > H * 1.15
        et, er, eb, el = T.edges(d, self.pad)
        self.parts: list[str] = []
        self.boxes: list[T.Box] = []
        self.warnings: list[str] = []
        slide = d.get("_slide")
        defs = T.gradient(d, self.c, W, H) + ('<filter id="soft" x="-20%" y="-20%" width="140%" height="160%">'
                       '<feDropShadow dx="0" dy="12" stdDeviation="18" flood-color="#000" flood-opacity="0.35"/></filter>')
        self.parts.append(T.header(W, H, defs))
        self.parts.append(f'<rect width="{W}" height="{H}" fill="{self.c["panel"] if plain else "url(#bgg)"}"/>')
        if not plain:
            cx = W * 0.92 - (slide[0] * W if slide else 0)
            self.parts.append(f'<circle cx="{cx:.1f}" cy="{H * 0.1:.1f}" r="{self.u * 0.32:.1f}" fill="{self.c["accent"]}" opacity="0.12"/>')
        self.fg = self.c["ink"] if plain else self.c["fg"]
        ends = (self.c["panel"],) if plain else (self.c["bg"], self.c["bg2"])
        self.hi = self.c["accent"] if min(_ratio(self.c["accent"], e) for e in ends) >= 3.2 else self.fg
        self.muted = self.c["ink_muted"] if plain else self.c["muted"]
        top = et
        if d.get("logo"):
            self.parts.append(T.logo(d, el, et, self.u))
            top += self.u * 0.12
        bottom = H - eb - (self.u * 0.06 if (d.get("footer", b.get("footer")) or slide) else 0)
        self.x0, self.y0, self.x1, self.y1 = el, top, W - er, bottom

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    def text(self, role: str, s: str, x: float, y: float, w: float, size: int, *, bold: bool = False, lines: int = 3,
             min_size: int | None = None, color: str | None = None, lh: float = 1.25, anchor: str = "start",
             family: str | None = None) -> float:
        """A wrapped text block at (x, y); returns its height."""
        family = family or (self.fh if bold else self.fb)
        color = color or self.fg
        plain, words = T.emphasis(s)
        f = T.fit(plain, family, bold, w, lines, max(8, size), max(8, min_size or round(size * 0.6)))
        ax = {"start": x, "middle": x + w / 2, "end": x + w}[anchor]
        svg, hh = T.text_lines(f, ax, y, family, bold, color, lh=lh, anchor=anchor, emph=words, accent=self.c["accent"])
        self.parts.append(f'<g id="txt-{role}">{svg}</g>')
        self.boxes.append(T.Box(role, x, y, w, hh, color, f.size, f))
        if words:
            self.boxes.append(T.Box(f"{role}-accent", x, y, w, hh, self.c["accent"], f.size))
        return hh

    def pill(self, role: str, label: str, x: float, y: float, size: int, max_w: float, *, tag: bool = False) -> tuple[float, float]:
        fn = T.tag if tag else T.pill
        svg, w, hh = fn(label, x, y, size, self.fb, self.c["accent"], self.c["on_accent"], max_w)
        self.parts.append(f'<g id="txt-{role}">{svg}</g>')
        cut = T.text_width(label, self.fb, True, size) > max_w - size * (1.4 if tag else 2.2)
        self.boxes.append(T.Box(role, x, y, w, hh, self.c["on_accent"], size, cut=cut, bg=self.c["accent"]))
        return w, hh

    def finish(self) -> T.Layout:
        d, b, W, H, u = self.d, self.b, self.W, self.H, self.u
        psvg, pbox = T.page_mark(d, b, H, u, self.muted, self.pad, self.x0)
        self.parts.append(psvg)
        if pbox:
            self.boxes.append(pbox)
        room = W - self.x0 - (W - self.x1) - (pbox.w + u * 0.04 if pbox else 0)
        fsvg, fbox = T.footer(d, b, W, H, u, self.muted, self.pad, max_w=room)
        self.parts.append(fsvg)
        if fbox:
            self.boxes.append(fbox)
        self.parts.append("</svg>")
        return T.Layout("".join(self.parts), self.boxes, warnings=self.warnings)


def _fit_stack(build, room: float, warn: list[str], what: str):
    """Run build(scale, measure_only) until its height fits room; returns the scale used."""
    for k in SCALES:
        if build(k, True) <= room:
            return k
    warn.append(f"{what} is taller than its room at 54 % size (shorten the copy)")
    return SCALES[-1]


def _measure(fr: Frame, fn) -> float:
    """Height of a block drawn into a throwaway copy of the frame state."""
    parts, boxes = fr.parts, fr.boxes
    fr.parts, fr.boxes = [], []
    try:
        return fn()
    finally:
        fr.parts, fr.boxes = parts, boxes


def _rounded_image(fr: Frame, uri: str, x: float, y: float, w: float, h: float, r: float) -> None:
    cid = _uid("clip")
    fr.parts.append(f'<clipPath id="{cid}"><rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r:.1f}"/></clipPath>'
                    f'<image x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" preserveAspectRatio="xMidYMid slice" '
                    f'clip-path="url(#{cid})" xlink:href="{uri}"/>')


# ------------------------------------------------------------------ quote
def quote(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """A quote with a large accent quotation mark, then author and role."""
    fr = Frame(d, b, W, H)
    u, w = fr.u, fr.w * (0.86 if fr.landscape else 1)

    def block(k: float, y: float) -> float:
        y0 = y
        mark = round(u * 0.2 * k)
        fr.parts.append(f'<g id="txt-mark"><text x="{fr.x0:.1f}" y="{y + mark * 0.8:.1f}" font-family="{T.esc(fr.fh)}" font-size="{mark}" '
                        f'font-weight="700" fill="{fr.c["accent"]}">“</text></g>')
        y += mark * 0.62
        y += fr.text("quote", d.get("quote", d.get("title", "")), fr.x0, y, w, round(u * 0.06 * k), bold=True, lines=6, lh=1.3)
        if d.get("author"):
            y += u * 0.04 * k
            fr.parts.append(f'<rect x="{fr.x0:.1f}" y="{y:.1f}" width="{u * 0.05 * k:.1f}" height="{u * 0.006:.1f}" fill="{fr.c["accent"]}"/>')
            y += u * 0.02 * k
            y += fr.text("author", d["author"], fr.x0, y, w, round(u * 0.034 * k), bold=True, lines=1)
        if d.get("role"):
            y += fr.text("role", d["role"], fr.x0, y + u * 0.008, w, round(u * 0.026 * k), lines=2, color=fr.muted)
        return y - y0

    k = _fit_stack(lambda k, _m: _measure(fr, lambda: block(k, 0)), fr.h, fr.warnings, "quote")
    hh = _measure(fr, lambda: block(k, 0))
    block(k, fr.y0 + max(0, (fr.h - hh) / 2))
    return fr.finish()


# ------------------------------------------------------------------ stat
def stat(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """One big number (value) with what it measures (label), an optional heading and source."""
    fr = Frame(d, b, W, H)
    u, w = fr.u, fr.w

    def block(k: float, y: float) -> float:
        y0 = y
        if d.get("eyebrow"):
            _, hh = fr.pill("eyebrow", d["eyebrow"], fr.x0, y, round(u * 0.026 * k), w, tag=True)
            y += hh + u * 0.03 * k
        if d.get("title"):
            y += fr.text("title", d["title"], fr.x0, y, w, round(u * 0.045 * k), bold=True, lines=2) + u * 0.02 * k
        y += fr.text("value", d.get("value", ""), fr.x0, y, w, round(u * 0.26 * k), bold=True, lines=1,
                     min_size=round(u * 0.1 * k), color=fr.hi, lh=1.05)
        y += fr.text("label", d.get("label", ""), fr.x0, y + u * 0.01, w, round(u * 0.05 * k), bold=True, lines=3)
        if d.get("subtitle") or d.get("source"):
            y += u * 0.03 * k
            y += fr.text("subtitle", d.get("subtitle") or d.get("source"), fr.x0, y, w, round(u * 0.028 * k), lines=3, color=fr.muted)
        return y - y0

    k = _fit_stack(lambda k, _m: _measure(fr, lambda: block(k, 0)), fr.h, fr.warnings, "stat")
    hh = _measure(fr, lambda: block(k, 0))
    block(k, fr.y0 + max(0, (fr.h - hh) / 2))
    return fr.finish()


# ------------------------------------------------------------------ list
def bullets(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """A heading and 2-8 items, numbered (numbered: true) or with accent dots."""
    fr = Frame(d, b, W, H)
    u, w = fr.u, fr.w
    items = [str(i) for i in d.get("items", [])]
    if len(items) > 8:
        fr.warnings.append(f"list shows 8 of {len(items)} items (split into two posts or a carousel)")
        items = items[:8]
    numbered = str(d.get("numbered", "")).strip().lower() in ("true", "yes", "on", "1")

    def block(k: float, y: float) -> float:
        y0 = y
        if d.get("eyebrow"):
            _, hh = fr.pill("eyebrow", d["eyebrow"], fr.x0, y, round(u * 0.026 * k), w, tag=True)
            y += hh + u * 0.03 * k
        y += fr.text("title", d.get("title", ""), fr.x0, y, w, round(u * 0.07 * k), bold=True, lines=3, lh=1.18)
        y += u * 0.045 * k
        size = round(u * 0.04 * k)
        mark = size * 1.6
        for n, item in enumerate(items, 1):
            cy = y + size * 0.8
            if numbered:
                fr.parts.append(f'<circle cx="{fr.x0 + mark / 2:.1f}" cy="{cy:.1f}" r="{mark / 2:.1f}" fill="{fr.c["accent"]}"/>')
                fr.boxes.append(T.Box(f"num{n}", fr.x0, cy - mark / 2, mark, mark, fr.c["on_accent"], round(size * 0.8), bg=fr.c["accent"]))
                fr.parts.append(f'<g id="txt-num{n}"><text x="{fr.x0 + mark / 2:.1f}" y="{cy + size * 0.33:.1f}" font-family="{T.esc(fr.fb)}" '
                                f'font-size="{round(size * 0.8)}" font-weight="700" fill="{fr.c["on_accent"]}" text-anchor="middle">{n}</text></g>')
            else:
                fr.parts.append(f'<circle cx="{fr.x0 + mark * 0.3:.1f}" cy="{cy:.1f}" r="{size * 0.22:.1f}" fill="{fr.c["accent"]}"/>')
            hh = fr.text(f"item{n}", item, fr.x0 + mark * 1.35, y, w - mark * 1.35, size, lines=2, lh=1.3)
            y += max(hh, mark) + size * 0.55
        if d.get("cta"):
            y += u * 0.02 * k
            _, hh = fr.pill("cta", d["cta"], fr.x0, y, round(u * 0.03 * k), w)
            y += hh
        return y - y0

    k = _fit_stack(lambda k, _m: _measure(fr, lambda: block(k, 0)), fr.h, fr.warnings, "list")
    hh = _measure(fr, lambda: block(k, 0))
    block(k, fr.y0 + max(0, (fr.h - hh) / 2))
    return fr.finish()


# ------------------------------------------------------------------ price
def price(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """Product, badge, big price with unit and struck-out old price, CTA; product cut-out when image is set."""
    fr = Frame(d, b, W, H)
    u = fr.u
    has_img = bool(d.get("image"))
    if has_img and fr.landscape:
        tx, tw = fr.x0, fr.w * 0.52
        img_box = (fr.x0 + fr.w * 0.56, fr.y0, fr.w * 0.44, fr.h)
    elif has_img:
        tx, tw = fr.x0, fr.w
        img_box = (fr.x0, fr.y0, fr.w, fr.h * 0.46)
    else:
        tx, tw, img_box = fr.x0, fr.w, None
    top = fr.y0 + (img_box[3] + u * 0.03 if img_box and not fr.landscape else 0)
    room = fr.y1 - top

    def block(k: float, y: float) -> float:
        y0 = y
        if d.get("badge"):
            _, hh = fr.pill("badge", d["badge"], tx, y, round(u * 0.03 * k), tw, tag=True)
            y += hh + u * 0.03 * k
        y += fr.text("title", d.get("title", ""), tx, y, tw, round(u * 0.06 * k), bold=True, lines=3, lh=1.18)
        y += u * 0.03 * k
        size = round(u * 0.14 * k)
        value = d.get("price", "")
        unit = d.get("unit", "")
        vw = T.text_width(value, fr.fh, True, size)
        while size > 12 and vw + T.text_width(unit, fr.fb, False, round(size * 0.3)) + size * 0.2 > tw:
            size -= 2
            vw = T.text_width(value, fr.fh, True, size)
        base = y + size * 0.95
        fr.parts.append(f'<g id="txt-price"><text x="{tx:.1f}" y="{base:.1f}" font-family="{T.esc(fr.fh)}" font-size="{size}" '
                        f'font-weight="700" fill="{fr.hi}">{T.esc(value)}</text></g>')
        fr.boxes.append(T.Box("price", tx, y, vw, size * 1.1, fr.hi, size))
        if unit:
            us = round(size * 0.3)
            fr.parts.append(f'<g id="txt-unit"><text x="{tx + vw + size * 0.12:.1f}" y="{base:.1f}" font-family="{T.esc(fr.fb)}" '
                            f'font-size="{us}" fill="{fr.muted}">{T.esc(unit)}</text></g>')
            fr.boxes.append(T.Box("unit", tx + vw + size * 0.12, base - us, T.text_width(unit, fr.fb, False, us), us * 1.3, fr.muted, us))
        y += size * 1.12
        if d.get("old_price"):
            os_ = round(u * 0.034 * k)
            ow = T.text_width(d["old_price"], fr.fb, False, os_)
            fr.parts.append(f'<g id="txt-old"><text x="{tx:.1f}" y="{y + os_:.1f}" font-family="{T.esc(fr.fb)}" font-size="{os_}" '
                            f'fill="{fr.fg}" opacity="0.85">{T.esc(d["old_price"])}</text></g>'
                            f'<line x1="{tx:.1f}" y1="{y + os_ * 0.62:.1f}" x2="{tx + ow:.1f}" y2="{y + os_ * 0.62:.1f}" '
                            f'stroke="{fr.fg}" stroke-width="{max(2, os_ / 12):.1f}"/>')
            fr.boxes.append(T.Box("old_price", tx, y, ow, os_ * 1.3, fr.fg, os_))
            y += os_ * 1.4
        if d.get("subtitle"):
            y += u * 0.015 * k
            y += fr.text("subtitle", d["subtitle"], tx, y, tw, round(u * 0.03 * k), lines=3, color=fr.muted, lh=1.4)
        if d.get("cta"):
            y += u * 0.035 * k
            _, hh = fr.pill("cta", d["cta"], tx, y, round(u * 0.032 * k), tw)
            y += hh
        return y - y0

    if img_box:
        _product(fr, d, *img_box)
    k = _fit_stack(lambda k, _m: _measure(fr, lambda: block(k, 0)), room, fr.warnings, "price block")
    hh = _measure(fr, lambda: block(k, 0))
    block(k, top + max(0, (room - hh) / 2))
    return fr.finish()


def _product(fr: Frame, d: dict, x: float, y: float, w: float, h: float) -> None:
    """The product cut out of its photo (unless cutout: false), with a soft shadow, contained in the box."""
    if str(d.get("cutout", True)).strip().lower() not in ("false", "no", "off", "0"):
        im = with_shadow(cutout(d["image"]))
    else:
        im = crop_to(d["image"], w, h, d.get("focus"))
    s = min(w / im.width, h / im.height)
    iw, ih = im.width * s, im.height * s
    fr.parts.append(f'<image x="{x + (w - iw) / 2:.1f}" y="{y + (h - ih) / 2:.1f}" width="{iw:.1f}" height="{ih:.1f}" '
                    f'xlink:href="{to_uri(im)}"/>')


# ------------------------------------------------------------------ product
def product(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """Product cut out of its photo on the brand background, with eyebrow/title/subtitle/CTA."""
    fr = Frame(d, b, W, H)
    u = fr.u
    if fr.landscape:
        _product(fr, d, fr.x0 + fr.w * 0.5, fr.y0, fr.w * 0.5, fr.h)
        tx, ty, tw, th = fr.x0, fr.y0, fr.w * 0.46, fr.h
    else:
        ih = fr.h * 0.55
        _product(fr, d, fr.x0, fr.y0, fr.w, ih)
        tx, ty, tw, th = fr.x0, fr.y0 + ih + u * 0.03, fr.w, fr.h - ih - u * 0.03
    txt, boxes, used = T.text_block(d, b, tx, 0, tw, th, u, fr.fg, fr.muted, fr.c["accent"], 0.085)
    if used > th + 1:
        fr.warnings.append(f"text block {used:.0f}px is taller than its room {th:.0f}px (shorten the copy)")
    y0 = ty + max(0, (th - used) / 2)
    for bx in boxes:
        bx.y += y0
    fr.parts.append(f'<g id="txt" transform="translate(0 {y0:.1f})">{txt}</g>')
    fr.boxes += boxes
    return fr.finish()


# ------------------------------------------------------------------ compare
def compare(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """Two sides (left/right, each label + image or items): before/after or A vs B."""
    fr = Frame(d, b, W, H)
    u = fr.u
    left, right = d.get("left", {}), d.get("right", {})
    before_after = d.get("mode", "vs") == "before-after"
    y = fr.y0
    if d.get("title"):
        y += fr.text("title", d["title"], fr.x0, y, fr.w, round(u * 0.06), bold=True, lines=2) + u * 0.035
    gap = u * 0.05
    stacked = H > W * 1.25  # tall formats: one side above the other
    if stacked:
        cw, ch = fr.w, (fr.y1 - y - gap) / 2
        cells = [(fr.x0, y), (fr.x0, y + ch + gap)]
    else:
        cw, ch = (fr.w - gap) / 2, fr.y1 - y
        cells = [(fr.x0, y), (fr.x0 + cw + gap, y)]
    defaults = ("ก่อน", "หลัง") if before_after else ("A", "B")
    for n, (side, (cx, cy)) in enumerate(zip((left, right), cells, strict=True)):
        label = side.get("label", defaults[n])
        if side.get("image"):
            _rounded_image(fr, image_uri(side, cw, ch), cx, cy, cw, ch, u * 0.03)
            fr.parts.append(f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="{u * 0.03:.1f}" '
                            f'fill="none" stroke="{fr.c["accent"] if n else fr.muted}" stroke-width="{u * 0.006:.1f}"/>')
            fr.pill(f"label{n}", label, cx + u * 0.025, cy + u * 0.025, round(u * 0.03), cw - u * 0.05, tag=True)
        else:
            fr.parts.append(f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="{u * 0.03:.1f}" '
                            f'fill="#ffffff" opacity="{0.12 if n else 0.06}"/>')
            iy = cy + u * 0.03
            _, hh = fr.pill(f"label{n}", label, cx + u * 0.03, iy, round(u * 0.032), cw - u * 0.06, tag=True)
            iy += hh + u * 0.03
            base = u * (0.034 if not stacked else 0.05)
            mark = "✓" if n else "•"
            all_items = side.get("items", [])
            items = all_items[:6]
            room = cy + ch - iy - u * 0.03

            def block(k: float, its: list, _n=n, _mark=mark, _iy=iy, _cx=cx, _base=base) -> float:
                size, t = max(8, round(_base * k)), 0.0
                for m, item in enumerate(its):
                    t += fr.text(f"side{_n}-{m}", f"{_mark}  {item}", _cx + u * 0.03, _iy + t, cw - u * 0.06, size,
                                 lines=2, lh=1.3) + size * 0.4
                return t

            # shrink to fit the panel first; drop items from the end only when the smallest size still overflows
            k = next((k for k in SCALES if k <= 1.0 and _measure(fr, lambda k=k, its=items: block(k, its)) <= room), None)
            while k is None and len(items) > 1:
                items = items[:-1]
                if _measure(fr, lambda its=items: block(SCALES[-1], its)) <= room:
                    k = SCALES[-1]
            k = k or SCALES[-1]
            if len(items) < len(all_items):
                fr.warnings.append(f"side {n + 1} shows {len(items)} of {len(all_items)} items")
            if block(k, items) > room:
                fr.warnings.append(f"side {n + 1}: items are taller than the panel (fewer or shorter items)")
    # the joint: an arrow for before/after, "VS" otherwise
    jx = fr.x0 + fr.w / 2
    jy = cells[1][1] - gap / 2 if stacked else y + ch / 2
    r = u * 0.05
    fr.parts.append(f'<circle cx="{jx:.1f}" cy="{jy:.1f}" r="{r:.1f}" fill="{fr.c["accent"]}"/>')
    glyph = ("↓" if stacked else "→") if before_after else "VS"
    gs = round(r * (1.0 if before_after else 0.75))
    fr.parts.append(f'<g id="txt-joint"><text x="{jx:.1f}" y="{jy + gs * 0.36:.1f}" font-family="{T.esc(fr.fh)}" font-size="{gs}" '
                    f'font-weight="700" fill="{fr.c["on_accent"]}" text-anchor="middle">{glyph}</text></g>')
    return fr.finish()


# ------------------------------------------------------------------ event
def _qr_uri(text: str) -> str:
    import segno

    return segno.make(text, error="m").png_data_uri(scale=12, border=2, dark="#000000", light="#ffffff")


def _icon(kind: str, x: float, y: float, s: float, color: str) -> str:
    sw = s * 0.11
    if kind == "date":
        return (f'<rect x="{x + sw:.1f}" y="{y + s * 0.18:.1f}" width="{s - 2 * sw:.1f}" height="{s * 0.74:.1f}" rx="{s * 0.12:.1f}" '
                f'fill="none" stroke="{color}" stroke-width="{sw:.1f}"/><line x1="{x + sw:.1f}" y1="{y + s * 0.42:.1f}" '
                f'x2="{x + s - sw:.1f}" y2="{y + s * 0.42:.1f}" stroke="{color}" stroke-width="{sw:.1f}"/>')
    if kind == "time":
        cx, cy = x + s / 2, y + s / 2
        return (f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{s * 0.4:.1f}" fill="none" stroke="{color}" stroke-width="{sw:.1f}"/>'
                f'<path d="M{cx:.1f} {cy - s * 0.22:.1f} V{cy:.1f} H{cx + s * 0.18:.1f}" fill="none" stroke="{color}" '
                f'stroke-width="{sw:.1f}" stroke-linecap="round"/>')
    cx = x + s / 2  # place: a map pin
    return (f'<path d="M{cx:.1f} {y + s * 0.95:.1f} C{cx - s * 0.5:.1f} {y + s * 0.5:.1f} {cx - s * 0.4:.1f} {y + s * 0.05:.1f} '
            f'{cx:.1f} {y + s * 0.05:.1f} C{cx + s * 0.4:.1f} {y + s * 0.05:.1f} {cx + s * 0.5:.1f} {y + s * 0.5:.1f} {cx:.1f} {y + s * 0.95:.1f}Z" '
            f'fill="none" stroke="{color}" stroke-width="{sw:.1f}"/><circle cx="{cx:.1f}" cy="{y + s * 0.38:.1f}" r="{s * 0.12:.1f}" fill="{color}"/>')


def event(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """Event announcement: title, date/time/place rows with icons, CTA, and a QR code when qr is set."""
    fr = Frame(d, b, W, H)
    u = fr.u
    qr = d.get("qr")
    qs = u * (0.26 if fr.landscape else 0.24)
    tw = fr.w - (qs + u * 0.05 if qr and fr.landscape else 0)
    room = fr.h - (qs + u * 0.1 if qr and not fr.landscape else 0)

    def block(k: float, y: float) -> float:
        y0 = y
        if d.get("eyebrow"):
            _, hh = fr.pill("eyebrow", d["eyebrow"], fr.x0, y, round(u * 0.026 * k), tw, tag=True)
            y += hh + u * 0.03 * k
        y += fr.text("title", d.get("title", ""), fr.x0, y, tw, round(u * 0.075 * k), bold=True, lines=3, lh=1.15)
        y += u * 0.05 * k
        size = round(u * 0.038 * k)
        for key in ("date", "time", "place"):
            if d.get(key):
                fr.parts.append(_icon(key, fr.x0, y + size * 0.05, size * 1.15, fr.c["accent"]))
                y += max(fr.text(key, d[key], fr.x0 + size * 1.7, y, tw - size * 1.7, size, bold=key == "date", lines=2), size * 1.3)
                y += size * 0.5
        if d.get("subtitle"):
            y += fr.text("subtitle", d["subtitle"], fr.x0, y, tw, round(u * 0.028 * k), lines=3, color=fr.muted, lh=1.4) + u * 0.01
        if d.get("cta"):
            y += u * 0.03 * k
            _, hh = fr.pill("cta", d["cta"], fr.x0, y, round(u * 0.032 * k), tw)
            y += hh
        return y - y0

    k = _fit_stack(lambda k, _m: _measure(fr, lambda: block(k, 0)), room, fr.warnings, "event block")
    hh = _measure(fr, lambda: block(k, 0))
    block(k, fr.y0 + max(0, (room - hh) / 2))
    if qr:
        qx = fr.x1 - qs if fr.landscape else fr.x0
        qy = fr.y0 + (fr.h - qs) / 2 if fr.landscape else fr.y1 - qs - u * 0.05
        pad = qs * 0.06
        fr.parts.append(f'<rect x="{qx - pad:.1f}" y="{qy - pad:.1f}" width="{qs + 2 * pad:.1f}" height="{qs + 2 * pad:.1f}" '
                        f'rx="{qs * 0.06:.1f}" fill="#ffffff"/>')
        fr.parts.append(f'<image x="{qx:.1f}" y="{qy:.1f}" width="{qs:.1f}" height="{qs:.1f}" style="image-rendering:optimizeSpeed" '
                        f'xlink:href="{_qr_uri(str(qr))}"/>')
        cap = d.get("qr_label", "สแกนเพื่อลงทะเบียน")
        fr.text("qr-label", cap, qx - pad, qy + qs + pad + u * 0.012, qs + 2 * pad, round(u * 0.024), lines=1, color=fr.muted,
                anchor="middle" if fr.landscape else "start")
    return fr.finish()


# ------------------------------------------------------------------ device mockups
def _phone(fr: Frame, uri: str, x: float, y: float, h: float) -> float:
    """Phone with a screenshot; returns its width."""
    w = h / 2.05
    r, bez = w * 0.15, w * 0.035
    fr.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r:.1f}" fill="#0b0b0c" filter="url(#soft)"/>')
    fr.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r:.1f}" fill="none" stroke="#3a3a3c" '
                    f'stroke-width="{bez * 0.35:.1f}"/>')
    _rounded_image(fr, uri, x + bez, y + bez, w - 2 * bez, h - 2 * bez, r - bez)
    iw, ih = w * 0.3, w * 0.085
    fr.parts.append(f'<rect x="{x + (w - iw) / 2:.1f}" y="{y + bez + ih * 0.5:.1f}" width="{iw:.1f}" height="{ih:.1f}" '
                    f'rx="{ih / 2:.1f}" fill="#0b0b0c"/>')
    return w


def _laptop(fr: Frame, uri: str, x: float, y: float, w: float) -> float:
    """Laptop with a screenshot; returns its height."""
    sw, bez = w * 0.84, w * 0.012
    sh = sw * 10 / 16
    sx = x + (w - sw) / 2
    fr.parts.append(f'<rect x="{sx:.1f}" y="{y:.1f}" width="{sw:.1f}" height="{sh:.1f}" rx="{w * 0.018:.1f}" fill="#111113" filter="url(#soft)"/>')
    _rounded_image(fr, uri, sx + bez, y + bez * 1.6, sw - 2 * bez, sh - bez * 2.6, w * 0.004)
    by, bh = y + sh, w * 0.035
    fr.parts.append(f'<path d="M{x:.1f} {by:.1f} H{x + w:.1f} L{x + w * 0.985:.1f} {by + bh:.1f} H{x + w * 0.015:.1f} Z" fill="#c9ccd1"/>'
                    f'<rect x="{x + w * 0.42:.1f}" y="{by:.1f}" width="{w * 0.16:.1f}" height="{bh * 0.35:.1f}" rx="{bh * 0.15:.1f}" fill="#a6a9af"/>')
    return sh + bh


def _browser(fr: Frame, uri: str, x: float, y: float, w: float, url: str) -> float:
    """Browser window with a screenshot; returns its height."""
    bar = w * 0.055
    h = bar + w * 10 / 16
    r = w * 0.016
    fr.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r:.1f}" fill="#f1f3f4" filter="url(#soft)"/>')
    for n, col in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        fr.parts.append(f'<circle cx="{x + bar * (0.6 + n * 0.45):.1f}" cy="{y + bar / 2:.1f}" r="{bar * 0.14:.1f}" fill="{col}"/>')
    ux, uw = x + bar * 2.2, w - bar * 3
    fr.parts.append(f'<rect x="{ux:.1f}" y="{y + bar * 0.2:.1f}" width="{uw:.1f}" height="{bar * 0.6:.1f}" rx="{bar * 0.3:.1f}" fill="#ffffff"/>')
    if url:
        us = round(bar * 0.3)
        fr.parts.append(f'<text x="{ux + bar * 0.35:.1f}" y="{y + bar * 0.6:.1f}" font-family="{T.esc(fr.fb)}" font-size="{us}" '
                        f'fill="#5f6368">{T.esc(T.clip(url, fr.fb, us, uw - bar * 0.7))}</text>')
    _rounded_image(fr, uri, x, y + bar, w, h - bar, 0)
    return h


def device(d: dict, b: dict, W: int, H: int) -> T.Layout:
    """Screenshot(s) in a device frame plus a text block. device: phone | laptop | browser | both
    (screen = desktop/laptop screenshot, screen_mobile = phone screenshot)."""
    fr = Frame(d, b, W, H)
    u = fr.u
    kind = d.get("device", "phone")
    if fr.landscape:
        tx, tw, th = fr.x0, fr.w * 0.42, fr.h
        vx, vy, vw, vh = fr.x0 + fr.w * 0.46, fr.y0, fr.w * 0.54, fr.h
    else:
        tx, tw = fr.x0, fr.w
        _, _, need = T.text_block(d, b, tx, 0, tw, fr.h * 0.4, u, fr.fg, fr.muted, fr.c["accent"], 0.07)
        th = min(need, fr.h * 0.4)
        vx, vy, vw, vh = fr.x0, fr.y0 + th + u * 0.06, fr.w, fr.h - th - u * 0.06
    phone_shot = d.get("screen_mobile") or d.get("screen")
    if kind == "phone":
        ph = min(vh, vw * 2.05)
        pw = ph / 2.05
        uri = to_uri(crop_to(phone_shot, pw, ph, d.get("focus", "0,0")))
        _phone(fr, uri, vx + (vw - pw) / 2, vy + (vh - ph) / 2, ph)
    else:
        lw = min(vw * (0.9 if kind == "both" else 1), vh / (0.84 * 10 / 16 + 0.035) * 0.98)
        lh = lw * (0.84 * 10 / 16) + lw * 0.035
        ly = vy + (vh - lh) / 2
        if kind == "browser":
            bh = lw * (0.055 + 10 / 16)
            if bh > vh:
                lw *= vh / bh
            uri = to_uri(crop_to(d["screen"], lw, lw * 10 / 16, d.get("focus", "0,0")))
            _browser(fr, uri, vx + (vw - lw) / 2, vy + (vh - lw * (0.055 + 10 / 16)) / 2, lw, d.get("url", ""))
        else:
            uri = to_uri(crop_to(d["screen"], lw * 0.84, lw * 0.84 * 10 / 16, d.get("focus", "0,0")))
            _laptop(fr, uri, vx, ly, lw)
            if kind == "both" and phone_shot:
                ph = lh * 0.78
                pw = ph / 2.05
                puri = to_uri(crop_to(d.get("screen_mobile") or d["screen"], pw, ph, d.get("focus", "0,0")))
                _phone(fr, puri, vx + vw - pw, ly + lh - ph + lh * 0.04, ph)
    txt, boxes, used = T.text_block(d, b, tx, 0, tw, th, u, fr.fg, fr.muted, fr.c["accent"], 0.08 if fr.landscape else 0.07)
    if used > th + 1:
        fr.warnings.append(f"text block {used:.0f}px is taller than its room {th:.0f}px (shorten the copy)")
    y0 = fr.y0 + max(0, (th - used) / 2)
    for bx in boxes:
        bx.y += y0
    fr.parts.append(f'<g id="txt" transform="translate(0 {y0:.1f})">{txt}</g>')
    fr.boxes += boxes
    return fr.finish()


LAYOUTS = {"quote": quote, "stat": stat, "list": bullets, "price": price, "compare": compare, "event": event,
           "product": product, "device": device}
