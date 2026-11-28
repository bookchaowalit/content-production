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
t = lay.read_text()
lib = wt / "lib/social-card.ts"
if lib.exists() or "SOCIAL_CARD" in t:
    fail("social card already present")

base = re.search(r"metadataBase: new URL\(([^()]+)\)", t)
if not base:
    fail("no metadataBase: new URL(...) in app/layout.tsx")
origin = base.group(1).strip()

og = re.search(r"^(\s*)openGraph: \{ (.*) \},\n", t, re.MULTILINE)
if not og:
    fail("no single-line root openGraph")
ind = og.group(1)
if re.search(r"^\s*twitter: \{\s*$", t, re.MULTILINE):
    fail("multi-line twitter block")
twitter_lines = re.findall(r"^\s*twitter:.*$", t, re.MULTILINE)
tw = re.search(r"^\s*twitter: \{ (.*) \},\n", t, re.MULTILINE)
if len(twitter_lines) > 1 or (twitter_lines and not tw):
    fail(f"twitter is not one single-line object literal: {twitter_lines[0].strip()}")
kept: list[str] = []
if tw:
    # keep only simple `key` / `key: value` entries; drop the text and image fields the card supplies
    for entry in (e.strip() for e in tw.group(1).split(",")):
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
    ? {{ openGraph: {{ images: [OG_IMAGE] }}, twitter: {{ card: "summary_large_image" as const, images: [OG_IMAGE.url] }} }}
    : {{ openGraph: {{}}, twitter: {{ card: "summary" as const }} }};
}}
""")

# import after the last import line; the constant right before `export const metadata`
at = imports[-1].end()
t = t[:at] + 'import { socialCard } from "@/lib/social-card";\n' + t[at:]
meta = re.search(r"^export const metadata", t, re.MULTILINE)
assert meta
t = (
    t[: meta.start()]
    + f"const SOCIAL_CARD = socialCard({origin});\n\n"
    + t[meta.start() :]
)

og = re.search(r"^(\s*)openGraph: \{ (.*) \},\n", t, re.MULTILINE)
assert og
og_line = f"{ind}openGraph: {{ {og.group(2)}, ...SOCIAL_CARD.openGraph }},\n"
tw_line = f"{ind}twitter: {{ {', '.join(kept)}, ...SOCIAL_CARD.twitter }},\n" if kept else f"{ind}twitter: SOCIAL_CARD.twitter,\n"
tw = re.search(r"^\s*twitter: \{ (.*) \},\n", t, re.MULTILINE)
if tw:
    t = t.replace(tw.group(0), tw_line)
    t = t.replace(og.group(0), og_line)
else:
    t = t.replace(og.group(0), og_line + tw_line)
lay.write_text(t)

fonts = re.search(r'import \{ ([^}]+) \} from "next/font/google"', t)
mock = ""
if fonts:
    names = [f.strip() for f in fonts.group(1).split(",")]
    mock = (
        '\nvi.mock("next/font/google", () => ({ '
        + ", ".join(
            f'{n}: () => ({{ variable: "font", className: "font" }})' for n in names
        )
        + " }));\n"
    )
(wt / "tests").mkdir(exist_ok=True)
(wt / "tests/og.test.ts").write_text(
    """import { describe, expect, it, vi } from "vitest";
import { isShareableOrigin, OG_IMAGE, socialCard } from "@/lib/social-card";
import { metadata } from "@/app/layout";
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
