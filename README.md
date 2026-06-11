# Biotech & Pharma News Curator

A self-contained daily news curator for biotech/pharma. It pulls the latest on
**drug approvals, clinical trials, the FDA/NIH regulatory landscape, and industry
news**, uses Claude to rewrite each item into clean headlines + one-line "why it
matters" summaries, and renders an aesthetic, self-contained HTML page — one
dated digest per run, with every item linked back to its source.

```
sources (config.yaml)
      │
      ▼
  fetcher.py ──▶ summarizer.py (Claude API) ──▶ renderer.py (Jinja2)
      │                                                │
   RSS + ClinicalTrials.gov API                 output/YYYY-MM-DD.html
                                                 output/latest.html
```

## Categories

| Section | Accent | Sources |
|---|---|---|
| Drug Approvals | 🟢 green | FDA drug approvals & press announcements |
| Clinical Trials | 🔵 blue | ClinicalTrials.gov API v2 (Phase 2/3 industry trials) |
| Patents Filed | 🟣 purple | Google Patents (recent biotech/pharma filings, **key-free**) |
| Regulatory Landscape | 🟠 amber | NIH news, FDA MedWatch safety |
| Industry News | ⚫ slate | STAT News, Fierce Pharma, Fierce Biotech |

All sources are configurable in [`config.yaml`](config.yaml).

## Setup

### Option A — conda (recommended)

```bash
conda env create -f environment.yml
conda activate biotech-news
```

### Option B — venv / pip

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### API key (optional)

The summarizer uses the Claude API to rewrite headlines/summaries. Set your key
to enable it:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

> **You don't need a key to run.** Without one — or with `--no-api` — the curator
> falls back to the raw source text. Fetching, the patents section, and HTML
> rendering all work fully offline of the model.

## Usage

Build today's digest (writes `output/YYYY-MM-DD.html` + `output/latest.html`):

```bash
python -m src.renderer                          # uses model from config.yaml
python -m src.renderer --open                   # ...and open it in your browser
python -m src.renderer --no-api                 # skip Claude, use raw source text
python -m src.renderer --model claude-haiku-4-5 # pick a model at run time
python -m src.renderer --model claude-sonnet-4-6 --open
python -m src.renderer --config config.yaml
```

**Running without an API key, manually:**

```bash
cd /Users/shagun/Documents/Biotech_news
conda activate biotech-news
python -m src.renderer --no-api --open    # no ANTHROPIC_API_KEY needed
```

**Choosing a model:** `--model` overrides `summarizer.model` in `config.yaml` for
that run. Accepts any current Claude ID (`claude-opus-4-8`, `claude-sonnet-4-6`,
`claude-haiku-4-5`). The same `--model` / `--no-api` flags work on the scheduler.

Run it daily on a schedule (builds now, then every day at 07:00 local):

```bash
python -m src.scheduler
python -m src.scheduler --at 06:30 --no-run-now
```

Prefer system cron? This one line does the same job:

```cron
0 7 * * *  cd /Users/shagun/Documents/Biotech_news && /path/to/conda/envs/biotech-news/bin/python -m src.renderer
```

## Customizing

- **Add/remove sources** — edit the `sources:` block in `config.yaml`. RSS feeds
  use `kind: rss` + `url`; ClinicalTrials.gov queries use `kind: ctgov` + `params`;
  patents use `kind: googlepatents` + a `query` search string.
- **Tune patents** — edit the `query` under the `patents:` category (any Google
  Patents search string) and its `lookback_days` (patents publish on a lag, so it
  defaults to 120 days; any category can set its own `lookback_days`).
- **Change the summarization model** — `summarizer.model` (default
  `claude-opus-4-8`; set `claude-sonnet-4-6` or `claude-haiku-4-5` for cheaper,
  faster runs).
- **Tune volume / recency** — `curator.max_items_per_category` and
  `curator.lookback_days`.
- **Restyle** — everything is in the single template
  [`templates/digest.html.j2`](templates/digest.html.j2) (embedded CSS, no build step).

## Project layout

```
Biotech_news/
├── .github/workflows/       # GitHub Actions: daily build + Pages publish
├── environment.yml          # conda environment
├── requirements.txt         # pip fallback
├── config.yaml              # sources, model, settings
├── templates/digest.html.j2 # aesthetic HTML (embedded CSS)
├── src/
│   ├── fetcher.py           # RSS + ClinicalTrials.gov + Google Patents pulls
│   ├── summarizer.py        # Claude API → headlines + summaries (graceful fallback)
│   ├── renderer.py          # orchestrate fetch→summarize→render
│   └── scheduler.py         # daily runs
└── output/                  # generated digests (gitignored)
```

## Deploy to GitHub (account `bio-coder-gungun`)

This repo ships a GitHub Actions workflow
([`.github/workflows/build-digest.yml`](.github/workflows/build-digest.yml)) that
rebuilds the digest **every day at 07:00 UTC** and publishes the result to
**GitHub Pages** — so you get a live, always-current page with zero servers to run.
You can also trigger it by hand from the repo's **Actions** tab.

### 1. Create the repo and push

On <https://github.com/bio-coder-gungun> click **New repository**, name it (e.g.
`biotech-news`), leave it empty (no README/license), and create it. Then, from this
folder:

```bash
git init
git add .
git commit -m "Biotech & pharma news curator"
git branch -M main
git remote add origin https://github.com/bio-coder-gungun/biotech-news.git
git push -u origin main
```

> `output/` is gitignored, so generated digests are **not** committed — Actions
> rebuilds them fresh and publishes via Pages. Nothing to clean up.

### 2. Add your Claude API key as a secret (optional)

In the repo: **Settings → Secrets and variables → Actions → New repository secret**.

- **Name:** `ANTHROPIC_API_KEY`
- **Value:** your `sk-ant-...` key

Without it the workflow still runs and falls back to raw source text — the key only
enables Claude-rewritten headlines/summaries. **Never commit the key**; it lives
only as a secret.

### 3. Turn on GitHub Pages

In the repo: **Settings → Pages → Build and deployment → Source → GitHub Actions**.
That's it — the workflow handles deployment.

### 4. Run it

Go to the **Actions** tab → **Build & publish digest** → **Run workflow** to build
immediately, or wait for the 07:00 UTC daily run. Your live digest will be at:

```
https://bio-coder-gungun.github.io/biotech-news/
```

(`latest.html` is served as the site's `index.html`. Change the cron schedule in
the workflow to adjust timing — note cron is always **UTC**.)
