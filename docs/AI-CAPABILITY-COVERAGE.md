# Where each production tool uses AI

What each tool of `catalog/production-tools.yaml` asks a model for, under which task name the Central
AI Gateway knows it (`GET /api/ai/capabilities`, SPEC-007 in `platform-ai-gateway-api`), and what runs
today. The model only proposes; the tool's own engine makes the file, so the file stays editable.

"Shadow" means the adapter is built and tested offline, and makes no live call until the owner
approves a price card and spending caps in the provider config (`mode: live`).

| Tool | AI does | Gateway task | Today |
|---|---|---|---|
| `documents-v1a` | brief to document fields | `text_generation` | shadow |
| `data-viz-v1a` | column mapping and chart type | `text_generation` | shadow |
| `marketing-v1a` | copy per channel | `text_generation` | shadow |
| `web-v1a` | sections and copy | `text_generation` | shadow |
| `workflow-v1a` | steps and roles | `text_generation` | shadow |
| `video-studio` | highlight proposals; speech to text | `text_generation`; `speech_to_text` | highlights: shadow, not in the app yet; speech: faster-whisper on the machine, or an OpenAI-compatible service set by the operator, not through the gateway |
| `audio-batch-v1a` | nothing | none | FFmpeg only |
| `scene3d-v1a` | choice of scene presets | `text_generation` | shadow |
| `graphics-v1a` | template choice and text | `text_generation` | shadow; pictures come from `art-cli`, below |
| `spreadsheet-v1a` | column mapping and formula intents | `text_generation` | shadow; whole path tested, below |
| `data-pipeline-v1a` | question to registered nodes | `text_generation` | shadow |
| `cad-v1a` | stated dimensions to parameters | `text_generation` | shadow |
| `bim-v1a` | nothing | none | reads the model file |
| `audio-master-v1a` | nothing | none | FFmpeg only |
| `game-v1a` | layout from a brief | `text_generation` | shadow |

Beside the catalog, `packages/art-cli` makes pictures: `art draft` on the local GPU, `art final`
through the gateway (`image_generation`, paid, price shown first).

Video, lip sync, sound, music, voice and 3D models from AI are not made here. They belong to `prod`
in `platform-infra-kit`, which asks the same gateway (`prod route`).

## Ask which model may do a task

```bash
book-production ai plan text_generation --policy balanced --max-usd 0.05 --privacy internal
```

It prints the option, its price and why the others were skipped, and starts nothing. Without options it
names local models only, for private data and no money. It reads a token with the scope `api:read` from
`AI_GATEWAY_API_READ_TOKEN`; a gateway model shows up as skipped for `scope` when that token may not run it.
In code: `CapabilityClient` in `brief_adapter_kit`.

The answer is advice about the model. A live call still needs the provider config with the owner's
price card, caps and approval; a plan never replaces them.

## The whole path, tested

`tests/test_ai_end_to_end.py` runs plan, model call and build over real HTTP against a stand-in gateway:
a brief becomes an `.xlsx` whose totals are live formulas in unlocked sheets. It also checks that no
option means no model call and that no token ends up in a file.
