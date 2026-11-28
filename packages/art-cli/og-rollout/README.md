# og-rollout

Scripts that add the 1200x630 social card (`public/og.png`) to Next.js app-router sites, one repository
per run. The card itself comes from `art batch spec.yaml` (template `card`, size `og`).

| Script | What it does |
|---|---|
| `claims.sh <repo> [spec.yaml]` | Lists absolute data claims ("nothing leaves the browser", SpeechRecognition use). Check each one against the code before it goes on a card. |
| `prep.sh <clone> <live-url> <png> [alt]` | Adds worktree `~/bookchaowalit-empire/worktrees/<owner>-<repo>-og` on branch `feat/og-image` (checked to belong to that clone; see `wt.sh`) and copies the card. With `alt`, also runs `transform.py`. |
| `transform.py <worktree> "<alt>"` | Writes `lib/social-card.ts`, spreads the card into the root `openGraph` and `twitter`, and writes `tests/og.test.ts`. Exits 2 with `MANUAL:` when the layout is not one it can edit safely. |
| `check.sh <worktree> <live-url> <port>` | Runs test, lint, typecheck and build, starts the site, then checks every sitemap and static page for `og:image`, `twitter:card`, `twitter:image` and an X title equal to `og:title`. |
| `ship.sh <clone> <path>...` | Commits only the given paths, fast-forwards `main`, pushes, removes the worktree and queues the repository on the local deploy-when-quota cron when that is installed. |

Logs go to `$OG_LOG_DIR`, default `~/.local/state/og-rollout/<repo>.log`.

## Rules learned in batch 1 (2026-11-28)

- **Root layout X card.** The root layout's X card sets only the card type and image, plus non-text
  fields such as `creator`. If the root sets a twitter title or description, it overrides every page.
  Without them, each page falls back to its own Open Graph title and description.
- **Data claims.** Every live site sends scrubbed Sentry error reports, so "Nothing leaves the browser"
  is false. Say what stays local instead, for example "Drafts are saved only in this browser".
- **Speech recognition.** The browser may recognise speech on its vendor's servers; say so.
- **Deploy limit.** Vercel allows about 80 deploys in 24 hours, so ship no more than about 15 sites a day.
- **Requeueing.** The deploy queue counts a repository as done by name. Requeue only with
  `deploy-pending.sh add owner/repo`; `ship.sh` already does this.
- **Layouts `transform.py` refuses.** These need the card added by hand:
  - no single-line root `openGraph`;
  - no `metadataBase: new URL(...)`;
  - a multi-line or referenced `twitter` block.
- **Per-page `openGraph`.** Pages that set their own `openGraph` also need the image on that page,
  because Next.js replaces the whole `openGraph` object, images included.
