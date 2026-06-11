"""Orchestrate the curator: fetch -> summarize -> render a dated HTML digest.

Run a one-shot build:
    python -m src.renderer            # uses config.yaml, writes output/YYYY-MM-DD.html
    python -m src.renderer --open     # ...and open it in your browser
    python -m src.renderer --config other.yaml
"""

from __future__ import annotations

import argparse
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import fetcher, summarizer

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "templates"


def _load_config(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _humanize(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).strftime("%b %d, %Y")


def build(
    config_path: Path,
    model_override: str | None = None,
    use_api: bool = True,
) -> Path:
    config = _load_config(config_path)
    cur = config["curator"]
    summ = config["summarizer"]

    model = model_override or summ["model"]

    output_dir = ROOT / cur.get("output_dir", "output")
    output_dir.mkdir(parents=True, exist_ok=True)

    categories: list[dict] = []
    total_items = 0

    for _key, source in config["sources"].items():
        label = source["label"]
        print(f"Fetching: {label} …")
        raw = fetcher.fetch_category(
            feeds=source["feeds"],
            # A category may widen/narrow the global window (patents publish on a
            # lag, so they need a longer lookback than news).
            lookback_days=source.get("lookback_days", cur.get("lookback_days", 7)),
            max_items=cur.get("max_items_per_category", 8),
        )
        print(f"  fetched {len(raw)} items; summarizing …")
        enriched = summarizer.summarize_category(
            category_label=label,
            items=raw,
            model=model,
            effort=summ.get("effort", "low"),
            max_tokens=summ.get("max_tokens", 8000),
            use_api=use_api,
        )
        for item in enriched:
            item["published_human"] = _humanize(item.get("published"))

        total_items += len(enriched)
        categories.append(
            {"label": label, "accent": source["accent"], "entries": enriched}
        )

    now = datetime.now(timezone.utc)
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml", "j2"]),
    )
    template = env.get_template("digest.html.j2")
    rendered = template.render(
        title=cur.get("title", "Biotech & Pharma Daily"),
        subtitle=cur.get("subtitle", ""),
        date_human=now.strftime("%A, %B %d, %Y"),
        generated_at=now.strftime("%Y-%m-%d %H:%M UTC"),
        model=model if use_api else "raw source text (no API)",
        categories=categories,
        total_items=total_items,
    )

    out_path = output_dir / f"{now.strftime('%Y-%m-%d')}.html"
    out_path.write_text(rendered, encoding="utf-8")

    # Maintain a stable latest.html pointer for easy bookmarking.
    (output_dir / "latest.html").write_text(rendered, encoding="utf-8")

    print(f"\n✓ Wrote {out_path} ({total_items} items)")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a biotech/pharma news digest.")
    parser.add_argument(
        "--config",
        default=str(ROOT / "config.yaml"),
        help="Path to config.yaml (default: ./config.yaml)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Override the summarizer model from config.yaml "
        "(e.g. claude-sonnet-4-6, claude-haiku-4-5, claude-opus-4-8).",
    )
    parser.add_argument(
        "--no-api",
        action="store_true",
        help="Skip the Claude API entirely and use raw source text. "
        "Runs fully offline of the model — no ANTHROPIC_API_KEY needed.",
    )
    parser.add_argument(
        "--open", action="store_true", help="Open the digest in a browser when done."
    )
    args = parser.parse_args()

    out_path = build(
        Path(args.config),
        model_override=args.model,
        use_api=not args.no_api,
    )
    if args.open:
        webbrowser.open(out_path.as_uri())


if __name__ == "__main__":
    main()
