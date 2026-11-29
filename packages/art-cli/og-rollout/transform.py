"""Add the 1200x630 social card (public/og.png) to a Next.js app router site.

usage: python3 transform.py <worktree> "<alt text>"

v2 (2026-11-28):
- writes a standalone lib/social-card.ts, so sites without lib/site.ts work too;
- reads the site origin from the root layout's `metadataBase: new URL(<expr>)`;
- the root layout's X card carries ONLY the card type and image (plus non-text fields such as
  site/creator): a root twitter title/description would override every page, while without them each
  page falls back to its own Open Graph title and description;
- refuses (exit 2, message) any layout it cannot edit safely: no single-line root openGraph, no
  metadataBase, a multi-line or referenced twitter block. Do those by hand.
"""

import json
import pathlib
import re
import sys
from typing import NoReturn


def fail(msg: str) -> NoReturn:
    print(f"MANUAL: {msg}")
    sys.exit(2)


wt, alt = pathlib.Path(sys.argv[1]), sys.argv[2]
lay = wt / "app/layout.tsx"
if not lay.exists():
    fail("no app/layout.tsx (src/app layouts are not handled: add the card by hand)")
pkg = json.loads((wt / "package.json").read_text()) if (wt / "package.json").exists() else {}
if "vitest" not in {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}:
    fail("the site does not test with Vitest; write tests/og.test.ts for its own runner by hand")
t = lay.read_text()
lib = wt / "lib/social-card.ts"
if lib.exists() or "SOCIAL_CARD" in t:
    fail("social card already present")

# only an unconditional `metadataBase: new URL(<expr>),` property line: a conditional one
# (`...(url ? { metadataBase: new URL(url) } : {})`) means the origin may be unset at build time
# ...and it must be a top-level property of the root metadata block (same indent as openGraph)
base = re.search(r"^([ \t]*)metadataBase: new URL\((\"[^\"]*\"|'[^']*'|[\w.]+)\),\s*$", t, re.MULTILINE)
if not base:
    fail("no unconditional `metadataBase: new URL(...)` line in app/layout.tsx")
origin = base.group(2).strip()



def root_span(text: str) -> tuple[int, int]:
    """Start and end of the `export const metadata = { ... };` object: only that block is edited."""
    m = re.search(r"^export const metadata\b[^=\n]*= \{\n", text, re.MULTILINE)
    if not m:
        fail("no `export const metadata = {` block")
    end = text.find("\n};", m.end())
    if end < 0:
        fail("cannot find the end of the metadata block (`};` on its own line)")
    return m.end(), end + 1  # keep the last property's newline inside the block


s0, e0 = root_span(t)
blk = t[s0:e0]
og = re.search(r"^([ \t]*)openGraph: \{ (.*) \},\n", blk, re.MULTILINE)
if not og:
    fail("no single-line root openGraph")
ind = og.group(1)
if not (s0 <= base.start() < e0) or base.group(1) != ind:
    fail("metadataBase is not a top-level property of `export const metadata`")
if re.search(r"""^\s*["'](twitter|openGraph|metadataBase)["']\s*:""", blk, re.MULTILINE):
    fail("quoted metadata keys: edit by hand")
if re.search(r"^\s*(openGraph|twitter)\s+:", blk, re.MULTILINE):
    fail("space before the colon of openGraph/twitter: edit by hand")
if re.search(r"""(^|[{,])\s*(images\b|["']images["']\s*:)""", og.group(2)):
    fail("the root openGraph already sets images: replace them with the card by hand")
if "//" in og.group(2) or "/*" in og.group(2):
    fail("a comment inside the root openGraph line: edit by hand")
if re.search(r"^[ \t]*\.\.\.", blk, re.MULTILINE):
    fail("a spread inside the root metadata could replace openGraph or twitter: edit by hand")
if re.search(r"^\s*twitter: \{\s*$", blk, re.MULTILINE):
    fail("multi-line twitter block")
# every openGraph/twitter key must start its own line: one written after another property on the same line
# would be missed here and end up declared twice
for key in ("openGraph", "twitter"):
    if len(re.findall(rf"\b{key}\s*:", blk)) != len(re.findall(rf"^\s*{key}\s*:", blk, re.MULTILINE)):
        fail(f"{key} shares a line with another property: edit by hand")
twitter_lines = re.findall(r"^\s*twitter:.*$", blk, re.MULTILINE)
tw = re.search(r"^\s*twitter: \{ (.*) \},\n", blk, re.MULTILINE)
if len(twitter_lines) > 1 or (twitter_lines and not tw):
    fail(f"twitter is not one single-line object literal: {twitter_lines[0].strip()}")
kept: list[str] = []
if tw:
    # keep only simple `key` / `key: value` entries; drop the text and image fields the card supplies
    for entry in (e.strip() for e in tw.group(1).split(",") if e.strip()):
        m = re.fullmatch(r"(\w+)(\s*:\s*(\"[^\"]*\"|'[^']*'|`[^`]*`|[\w.]+))?", entry)
        if not m:
            fail(f"twitter entry it cannot read safely: {entry}")
        if m.group(1) not in ("card", "title", "description", "images"):
            kept.append(entry)
imports = list(re.finditer(r"^import .*;\n", t, re.MULTILINE))
if not imports:
    fail("no single-line import statements")
if not re.search(r"^export const metadata", t, re.MULTILINE):
    fail("no `export const metadata`")
test_file = wt / "tests/og.test.ts"
if test_file.exists():
    fail("tests/og.test.ts already exists; merge the social-card test into it by hand")

lib.parent.mkdir(exist_ok=True)
lib.write_text(f"""/** Shared 1200x630 social card (public/og.png, made with the `art` CLI card template). */
export const OG_IMAGE = {{ url: "/og.png", width: 1200, height: 630, alt: {json.dumps(alt)} }} as const;

/** Crawlers cannot fetch an image from a loopback or plain-http origin, so those builds announce no image card. */
export function isShareableOrigin(url: string): boolean {{
  const {{ protocol, hostname }} = new URL(url);
  const loopback = hostname === "localhost" || hostname.endsWith(".localhost") || hostname === "[::1]" || /^127\\./.test(hostname) || hostname === "0.0.0.0";
  return protocol === "https:" && !loopback;
}}

/** Image fields the root openGraph / twitter metadata spreads in (a small text card when the origin is not shareable). */
export function socialCard(origin: string) {{
  return isShareableOrigin(origin)
    ? {{ openGraph: {{ images: [OG_IMAGE] }}, twitter: {{ card: "summary_large_image" as const, images: [{{ url: OG_IMAGE.url, alt: OG_IMAGE.alt }}] }} }}
    : {{ openGraph: {{ images: [] }}, twitter: {{ card: "summary" as const, images: [] }} }};  // clear any image the layout already had
}}
""")

# import after the last import line; the constant right before `export const metadata`
at = imports[-1].end()
# relative paths: works whether or not the project maps the @/* alias (or maps it to src/)
t = t[:at] + 'import { socialCard } from "../lib/social-card";\n' + t[at:]
meta = re.search(r"^export const metadata", t, re.MULTILINE)
assert meta
# a URL object or other expression goes through String(): the helper takes the origin as text
card_arg = origin if re.fullmatch(r'"[^"]*"', origin) else f"String({origin})"
t = (
    t[: meta.start()]
    + f"const SOCIAL_CARD = socialCard({card_arg});\n\n"
    + t[meta.start() :]
)

s0, e0 = root_span(t)
blk = t[s0:e0]
og = re.search(r"^(\s*)openGraph: \{ (.*) \},\n", blk, re.MULTILINE)
assert og
og_body = og.group(2).rstrip().rstrip(",").rstrip()  # `{ title, }` is valid TS: no double comma
og_line = f"{ind}openGraph: {{ {og_body}, ...SOCIAL_CARD.openGraph }},\n"
tw_line = f"{ind}twitter: {{ {', '.join(kept)}, ...SOCIAL_CARD.twitter }},\n" if kept else f"{ind}twitter: SOCIAL_CARD.twitter,\n"
tw = re.search(r"^\s*twitter: \{ (.*) \},\n", blk, re.MULTILINE)
if tw:
    blk = blk.replace(tw.group(0), tw_line, 1)
    blk = blk.replace(og.group(0), og_line, 1)
else:
    blk = blk.replace(og.group(0), og_line + tw_line, 1)
t = t[:s0] + blk + t[e0:]
lay.write_text(t)

# the test imports app/layout, so every font loader it calls must be mocked (the Next compiler is not there)
google: list[str] = []
for m in re.finditer(r"""import\s*\{([^}]+)\}\s*from\s*["']next/font/google["']""", t):
    # `Inter as BrandInter` mocks the export name Inter
    google += [f.strip().split(" as ")[0].strip() for f in m.group(1).split(",") if f.strip()]
mock = ""
if google:
    mock += (
        '\nvi.mock("next/font/google", () => ({ '
        + ", ".join(f'{n}: () => ({{ variable: "font", className: "font" }})' for n in dict.fromkeys(google))
        + " }));\n"
    )
if re.search(r"""from\s*["']next/font/local["']""", t):
    mock += '\nvi.mock("next/font/local", () => ({ default: () => ({ variable: "font", className: "font" }) }));\n'
(wt / "tests").mkdir(exist_ok=True)
(wt / "tests/og.test.ts").write_text(
    """import { describe, expect, it, vi } from "vitest";
import { isShareableOrigin, OG_IMAGE, socialCard } from "../lib/social-card";
import { metadata } from "../app/layout";
"""
    + mock
    + """
describe("social card", () => {
  it("announces the 1200x630 card only for a public https origin", () => {
    expect(isShareableOrigin("https://example.com")).toBe(true);
    expect(isShareableOrigin("http://example.com")).toBe(false);
    expect(isShareableOrigin("https://localhost:3000")).toBe(false);
    expect(isShareableOrigin("https://127.0.0.1")).toBe(false);
    expect(OG_IMAGE).toMatchObject({ url: "/og.png", width: 1200, height: 630 });
  });

  it("gives a public origin the image card and any other origin a text card", () => {
    // literal expectations: a helper that dropped the image would fail here
    expect(socialCard("https://example.com")).toEqual({
      openGraph: { images: [{ url: "/og.png", width: 1200, height: 630, alt: OG_IMAGE.alt }] },
      twitter: { card: "summary_large_image", images: [{ url: "/og.png", alt: OG_IMAGE.alt }] },
    });
    expect(OG_IMAGE.alt.length).toBeGreaterThan(0);
    expect(socialCard("http://localhost:3000")).toEqual({ openGraph: { images: [] }, twitter: { card: "summary", images: [] } });
  });

  it("puts the card on the root metadata that every page inherits", () => {
    const card = socialCard(String(metadata.metadataBase));
    expect(metadata.openGraph).toMatchObject(card.openGraph);
    expect(metadata.twitter).toMatchObject(card.twitter);
    // Pages fall back to their own Open Graph title for the X card only when the root sets no twitter title.
    expect(metadata.twitter).not.toHaveProperty("title");
    expect(metadata.twitter).not.toHaveProperty("description");
  });
});
"""
)
print("ok")
