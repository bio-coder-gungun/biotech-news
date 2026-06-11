"""Turn raw fetched items into clean, curated highlights using the Claude API.

For each category we make a single batched call: Claude rewrites every item into
a punchy headline plus a one-sentence "why it matters" summary, and flags the
single most important item. Using one call per category keeps cost and latency
down and gives the model cross-item context to pick the highlight.

If ANTHROPIC_API_KEY is not set (or the API call fails), we fall back to the raw
source text so the digest still renders — the curator degrades gracefully rather
than failing the whole run.
"""

from __future__ import annotations

import json
import os

import anthropic

# Per the claude-api guidance, default to the latest Opus. Overridable in
# config.yaml (summarizer.model) — e.g. claude-sonnet-4-6 for cheaper runs.
_SYSTEM = (
    "You are a biotech and pharmaceutical news editor. You write crisp, factual "
    "highlights for a daily digest read by scientists, investors, and clinicians. "
    "Never invent facts, drug names, trial phases, or numbers that are not in the "
    "source text. Keep headlines under 14 words and summaries to one sentence."
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "headline": {"type": "string"},
                    "summary": {"type": "string"},
                    "is_highlight": {"type": "boolean"},
                },
                "required": ["index", "headline", "summary", "is_highlight"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def _build_prompt(category_label: str, items: list[dict]) -> str:
    lines = [
        f"Category: {category_label}",
        "",
        "Rewrite each of the following news items into a clean headline and a "
        "one-sentence summary of why it matters. Mark exactly one item (the most "
        "consequential) with is_highlight=true; all others false. Preserve the "
        "given index for each item.",
        "",
    ]
    for i, item in enumerate(items):
        lines.append(f"[{i}] SOURCE: {item['source']}")
        lines.append(f"    TITLE: {item['title']}")
        if item["summary"]:
            lines.append(f"    DETAIL: {item['summary'][:600]}")
        lines.append("")
    return "\n".join(lines)


def _fallback(items: list[dict]) -> list[dict]:
    """No API key / API error: pass through the raw source text."""
    enriched = []
    for i, item in enumerate(items):
        enriched.append(
            {
                **item,
                "headline": item["title"],
                "summary": (item["summary"][:240] or "No summary available."),
                "is_highlight": i == 0,
            }
        )
    return enriched


def summarize_category(
    category_label: str,
    items: list[dict],
    model: str,
    effort: str = "low",
    max_tokens: int = 8000,
    use_api: bool = True,
) -> list[dict]:
    """Return items enriched with `headline`, `summary`, and `is_highlight`.

    Set use_api=False to deliberately skip Claude and pass through raw source
    text (also the automatic behaviour when ANTHROPIC_API_KEY is unset).
    """
    if not items:
        return []
    if not use_api:
        print("  · API disabled (--no-api) — using raw source text")
        return _fallback(items)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("  ! ANTHROPIC_API_KEY not set — using raw source text")
        return _fallback(items)

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=_SYSTEM,
            output_config={
                "effort": effort,
                "format": {"type": "json_schema", "schema": _SCHEMA},
            },
            messages=[{"role": "user", "content": _build_prompt(category_label, items)}],
        )
        if response.stop_reason == "refusal":
            print("  ! model declined to summarize — using raw source text")
            return _fallback(items)

        text = next(b.text for b in response.content if b.type == "text")
        parsed = json.loads(text)
    except Exception as exc:  # noqa: BLE001 — never let a bad call kill the digest
        print(f"  ! summarization failed ({exc}) — using raw source text")
        return _fallback(items)

    # Merge the model's headline/summary back onto the original items by index.
    by_index = {entry["index"]: entry for entry in parsed.get("items", [])}
    enriched: list[dict] = []
    highlight_used = False
    for i, item in enumerate(items):
        entry = by_index.get(i, {})
        is_highlight = bool(entry.get("is_highlight")) and not highlight_used
        if is_highlight:
            highlight_used = True
        enriched.append(
            {
                **item,
                "headline": entry.get("headline") or item["title"],
                "summary": entry.get("summary") or item["summary"][:240],
                "is_highlight": is_highlight,
            }
        )
    return enriched
