# art-cli

`art` is a workstation command for cheap image work. The model (or a person) picks parameters; the
tool draws. It keeps AI cost down in two ways: an agent sends a short JSON spec instead of writing
SVG/HTML, and it reads one contact sheet plus OK/WARN lines instead of opening every image.

| Command | What | Cost |
|---|---|---|
| `art draft "prompt" -n 8` | SD-Turbo on the local NVIDIA GPU, every image + `contact.png` | free |
| `art template poster\|split\|card --data '{..}' --size square,story,og` | brand layout with real-font measuring and Thai word wrap | free |
| `art template quote\|stat\|list\|price\|compare\|event\|product\|device` | content layouts: quote, big number, numbered list, price tag, before/after or A vs B, event with QR, product cut-out, screenshots in phone/laptop/browser frames | free |
| `art cutout photo.jpg [--shadow]` | remove the background (rembg, CPU) and add a soft shadow | free |
| `art sizes` | every size preset with its platform safe zone | free |
| `art batch spec.yaml` | jobs × sizes, `report.json` + `contact.png` | free |
| `art check OUT_DIR` | re-print size, overflow and WCAG contrast warnings | free |
| `art text img.png --title ..` | text overlay on an existing image | free |
| `art final "prompt"` | ai-gateway image (`/api/ai/media/requests`), dry-run price first, `--max-usd` cap | paid |
| `art 3d turntable\|shot\|logo` | Blender Cycles studio renders, mp4/gif, Thai 3D text via Inkscape | free |

Template data keys: `title`, `subtitle`, `eyebrow`, `cta`, `image`, `focus`, `logo`, `footer`; the
content layouts add their own (`quote/author/role`, `value/label/source`, `items/numbered`,
`price/unit/old_price/badge`, `left/right/mode`, `date/time/place/qr`, `device/screen/screen_mobile/url`).
Write `*word*` in a title to colour it with the brand accent (a lone `*`, as in `3*5`, stays as written; `\*` prints a literal asterisk). `focus` is `auto` (faces, then detail),
`center`, `top`, `bottom`, `left`, `right` or `x,y` fractions; photos are cut around it.

Sizes: `square`, `portrait`, `story`, `og`, `landscape`, `thumb`, `a4`, platform presets (`reel`,
`tiktok`, `yt-banner`, `line-richmenu`, `line-richmenu-compact`, `marketplace`, `fb-cover`, `x-header`,
`linkedin-banner`, `linkedin-post`, `pinterest`, `email-header`) or `WxH`. Presets with a UI safe zone
push text out of the bands the platform covers, and `check` warns when text still reaches one.

A batch job with `slides: [{template, data}, ...]` is a carousel: `name-01`, `name-02`, ... per size,
one gradient across the set, `n / total` and a swipe hint on each slide, shared `data` (logo, footer).

Brands are JSON files in `art_cli/brands/` (`--brand NAME`) or any path; missing keys fall back to
`default.json`. Thai fonts installed: Prompt, Kanit, IBM Plex Sans Thai, Noto Sans/Serif Thai,
Sarabun, Mitr, Chakra Petch, Bai Jamjuree, Charm (script), Itim (hand-drawn).

## Install

```bash
./install.sh            # ~/.local/opt/art-venv, ~/.local/bin/art, resvg, Thai/Latin OFL fonts
ART_GPU=0 ./install.sh  # without torch/diffusers
```

Runtimes found on `PATH`: `resvg` (required for templates), `blender` and `ffmpeg` (`art 3d`),
`inkscape` (`art 3d logo --text`). On WSL the wrapper adds `/usr/lib/wsl/lib` for CUDA.

## How it decides quality

- Text width is measured with the real font file (Pillow + raqm); Thai is split with pythainlp
  `newmm`, so lines never break inside a word. Too long → shrink to a floor → ellipsis + WARN.
- Contrast: each picture is also rendered without its text group; the worst 10 % of background
  pixels under every text box must reach WCAG 3:1 (titles, large text) or 4.5:1.
- `art final` sends an `Idempotency-Key` and prints it first; after a broken run, rerun with
  `--idempotency-key <key>` and the gateway returns that job instead of charging again.
- `art final` reads the gateway token from `$CLAUDE_ART_TOKEN` or Infisical `/ai-media`
  `CLAUDE_ART_TOKEN` at run time and never prints it. Spend is capped per subject by the gateway.
- `art 3d` normalises any glb/gltf/obj/fbx/stl/ply/usd/blend model, lights it with three area lights
  over a shadow-catcher floor, fits the camera to width and height, renders RGBA on CUDA with GPU
  denoising, then composites the background. Logos use the Standard view so brand colours stay exact.

## Site social cards

`og-rollout/` holds the scripts that put `public/og.png` cards on Next.js sites, plus the rules learned in
the first rollout (see its README).

## Test

```bash
uv pip install -e ".[dev]" && python -m pytest
```

## Known gaps

- `art 3d` frames the camera from the swept circle (2 × radius) and the height seen at the shot's
  elevation, plus a margin, not from a full perspective projection of every vertex. Very deep or
  very tall models at steep angles can come out a little loose or tight; pass `--lens` or use
  `--frames 2` to preview first.
- `art 3d` on a `.blend` whose visible mesh has a parent that is hidden from render (or sits in a hidden
  collection): the parent is not linked, so the mesh is not attached to the turntable pivot and is not
  normalised. Unparent it in the file or make the parent visible.
- `*word*` emphasis colours every occurrence of the marked words in that title, not only the marked
  one (the wrapped lines are matched by text, not by position). Mark a word that appears once.
- `art 3d` on a `.blend` mesh that is hidden in the viewport but enabled for render: framing reads the
  viewport-evaluated scene, so that mesh is not measured (a file with only such meshes stops with "no
  visible geometry"). Enable it in the viewport.
- `art check` contrast takes the 10th percentile over the whole text box, so one short word over a
  low-contrast patch of a busy photo can pass. Look at short titles on photos yourself, or use `card`.
- `price` (landscape, with a product picture): a long `old_price` is not width-limited and can run into
  the picture column. Keep `old_price` to the price itself (`฿499`).
- `art final --idempotency-key` resume asks the gateway with `expected_reserved_usd: 0`; for a job that
  costs under half a cent the gateway rounds both to 0 and would start a new job for an unknown key.
  Image jobs cost more than that, so this only matters for a future near-free route.
