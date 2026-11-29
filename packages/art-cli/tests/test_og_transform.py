"""og-rollout/transform.py edits a Next.js root layout safely or refuses."""

import pathlib
import subprocess
import sys

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "og-rollout" / "transform.py"

LAYOUT = """import type { Metadata } from "next";
import { Inter } from "next/font/google";

const inter = Inter({ subsets: ["latin"] });

export const metadata: Metadata = {
  metadataBase: new URL("https://demo.example.com"),
  openGraph: { type: "website", title, description, siteName: "Demo" },
  twitter: { card: "summary", title, description, creator: "@demo" },
};
"""


def run(tmp_path: pathlib.Path, layout: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "app").mkdir()
    (tmp_path / "app/layout.tsx").write_text(layout)
    if not (tmp_path / "package.json").exists():
        (tmp_path / "package.json").write_text('{"devDependencies": {"vitest": "^3"}}')
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(tmp_path), "Demo card"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_spreads_card_and_drops_root_twitter_text(tmp_path: pathlib.Path) -> None:
    res = run(tmp_path, LAYOUT)
    assert res.returncode == 0, res.stdout + res.stderr
    out = (tmp_path / "app/layout.tsx").read_text()
    assert 'import { socialCard } from "../lib/social-card";' in out
    assert 'const SOCIAL_CARD = socialCard("https://demo.example.com");' in out
    assert 'siteName: "Demo", ...SOCIAL_CARD.openGraph }' in out
    assert 'twitter: { creator: "@demo", ...SOCIAL_CARD.twitter },' in out
    assert 'card: "summary"' not in out
    assert "title, description, creator" not in out
    assert 'alt: "Demo card"' in (tmp_path / "lib/social-card.ts").read_text()
    test = (tmp_path / "tests/og.test.ts").read_text()
    assert 'vi.mock("next/font/google"' in test
    assert 'not.toHaveProperty("title")' in test


def test_adds_twitter_when_missing(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace(
        '  twitter: { card: "summary", title, description, creator: "@demo" },\n', ""
    )
    assert run(tmp_path, layout).returncode == 0
    assert (
        "  twitter: SOCIAL_CARD.twitter,\n" in (tmp_path / "app/layout.tsx").read_text()
    )


def test_refuses_layout_without_root_open_graph(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace(
        '  openGraph: { type: "website", title, description, siteName: "Demo" },\n', ""
    )
    res = run(tmp_path, layout)
    assert res.returncode == 2
    assert "MANUAL" in res.stdout
    assert not (tmp_path / "lib/social-card.ts").exists()


def test_keeps_single_quoted_entries_and_drops_their_text(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('creator: "@demo" }', "creator: '@demo', site: '@demo' }").replace(
        "title, description, creator", "title: 'Hello', description, creator"
    )
    assert run(tmp_path, layout).returncode == 0
    assert "twitter: { creator: '@demo', site: '@demo', ...SOCIAL_CARD.twitter }," in (tmp_path / "app/layout.tsx").read_text()


def test_refuses_twitter_it_cannot_read_and_writes_nothing(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('twitter: { card: "summary", title, description, creator: "@demo" },', "twitter: makeTwitter(),")
    res = run(tmp_path, layout)
    assert res.returncode == 2
    assert not (tmp_path / "lib/social-card.ts").exists()
    assert (tmp_path / "app/layout.tsx").read_text() == layout


def test_refuses_to_overwrite_an_existing_og_test(tmp_path: pathlib.Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/og.test.ts").write_text("// mine\n")
    res = run(tmp_path, LAYOUT)
    assert res.returncode == 2
    assert (tmp_path / "tests/og.test.ts").read_text() == "// mine\n"
    assert not (tmp_path / "lib/social-card.ts").exists()


def test_edits_only_the_root_metadata_block(tmp_path: pathlib.Path) -> None:
    helper = 'const pageMeta = {\n  openGraph: { type: "article" },\n};\n\n'
    layout = LAYOUT.replace("export const metadata", helper + "export const metadata")
    assert run(tmp_path, layout).returncode == 0
    out = (tmp_path / "app/layout.tsx").read_text()
    assert '  openGraph: { type: "article" },\n};' in out  # helper untouched
    assert out.index("const SOCIAL_CARD") < out.index("...SOCIAL_CARD.openGraph")


def test_trailing_comma_in_open_graph_gets_no_second_comma(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('siteName: "Demo" },', 'siteName: "Demo", },')
    assert run(tmp_path, layout).returncode == 0
    out = (tmp_path / "app/layout.tsx").read_text()
    assert ",," not in out.replace(" ", "")
    assert 'siteName: "Demo", ...SOCIAL_CARD.openGraph }' in out


def test_refuses_a_conditional_metadata_base(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace(
        '  metadataBase: new URL("https://demo.example.com"),\n',
        "  ...(site.publicUrl ? { metadataBase: new URL(site.publicUrl) } : {}),\n",
    )
    res = run(tmp_path, layout)
    assert res.returncode == 2 and "unconditional" in res.stdout
    assert not (tmp_path / "lib/social-card.ts").exists()


def test_accepts_a_constant_metadata_base(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('new URL("https://demo.example.com")', "new URL(SITE_URL)")
    assert run(tmp_path, layout).returncode == 0
    assert "socialCard(String(SITE_URL))" in (tmp_path / "app/layout.tsx").read_text()  # a URL object works too


def test_refuses_a_site_without_vitest(tmp_path: pathlib.Path) -> None:
    (tmp_path / "package.json").write_text('{"scripts": {"test": "node --test"}}')
    res = run(tmp_path, LAYOUT)
    assert res.returncode == 2 and "Vitest" in res.stdout


def test_refuses_a_nested_metadata_base(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace(
        '  metadataBase: new URL("https://demo.example.com"),\n',
        '  ...(process.env.URL\n    ? {\n        metadataBase: new URL("https://demo.example.com"),\n      }\n    : {}),\n',
    )
    res = run(tmp_path, layout)
    assert res.returncode == 2 and "top-level" in res.stdout


def test_font_alias_mocks_the_export_name(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('import { Inter } from "next/font/google";', 'import { Inter as BrandInter } from "next/font/google";')
    assert run(tmp_path, layout).returncode == 0
    test = (tmp_path / "tests/og.test.ts").read_text()
    assert "Inter: () =>" in test and "as BrandInter" not in test


def test_refuses_a_spread_in_root_metadata(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('  twitter: {', "  ...shared,\n  twitter: {")
    res = run(tmp_path, layout)
    assert res.returncode == 2 and "spread" in res.stdout
    assert not (tmp_path / "lib/social-card.ts").exists()


def test_mocks_every_font_loader(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace(
        'import { Inter } from "next/font/google";',
        "import { Inter } from 'next/font/google';\nimport {\n  Prompt,\n} from \"next/font/google\";\n"
        'import localFont from "next/font/local";',
    )
    assert run(tmp_path, layout).returncode == 0
    test = (tmp_path / "tests/og.test.ts").read_text()
    assert "Inter: () =>" in test and "Prompt: () =>" in test
    assert 'vi.mock("next/font/local", () => ({ default:' in test
    assert 'expect(socialCard("https://example.com")).toEqual' in test


def test_refuses_a_spaced_colon_or_a_comment_in_open_graph(tmp_path: pathlib.Path) -> None:
    res = run(tmp_path, LAYOUT.replace("  twitter: {", "  twitter : {"))
    assert res.returncode == 2
    other = tmp_path / "b"
    other.mkdir()
    res = run(other, LAYOUT.replace('siteName: "Demo" }', 'siteName: "Demo", /* brand */ }'))
    assert res.returncode == 2 and "comment" in res.stdout


def test_refuses_a_root_open_graph_that_already_has_images(tmp_path: pathlib.Path) -> None:
    res = run(tmp_path, LAYOUT.replace('siteName: "Demo" }', 'siteName: "Demo", images: ["/old.png"] }'))
    assert res.returncode == 2 and "images" in res.stdout
    assert "SOCIAL_CARD" not in (tmp_path / "app/layout.tsx").read_text()


def test_refuses_a_quoted_images_key(tmp_path: pathlib.Path) -> None:
    res = run(tmp_path, LAYOUT.replace('siteName: "Demo" }', 'siteName: "Demo", "images": ["/old.png"] }'))
    assert res.returncode == 2


def test_refuses_twitter_on_the_same_line_as_another_property(tmp_path: pathlib.Path) -> None:
    layout = LAYOUT.replace('  twitter: { card: "summary", title, description, creator: "@demo" },\n', "").replace(
        '  metadataBase: new URL("https://demo.example.com"),',
        '  metadataBase: new URL("https://demo.example.com"),\n  title: "Demo", twitter: { card: "summary" },',
    )
    res = run(tmp_path, layout)
    assert res.returncode == 2 and "shares a line" in res.stdout
