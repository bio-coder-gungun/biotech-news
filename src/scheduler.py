"""Run the curator on a daily schedule.

    python -m src.scheduler                 # build now, then daily at 07:00 local
    python -m src.scheduler --at 06:30      # daily at 06:30 instead
    python -m src.scheduler --no-run-now    # wait for the first scheduled time

Leave it running (e.g. in tmux, a systemd service, or a launchd agent). For a
truly hands-off setup, a system cron entry calling `python -m src.renderer` is
also fine — this scheduler is the zero-extra-infrastructure option.
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from pathlib import Path

import schedule

from .renderer import build

ROOT = Path(__file__).resolve().parent.parent


def _job(config_path: Path, model: str | None, use_api: bool) -> None:
    print(f"\n=== Run started {datetime.now().isoformat(timespec='seconds')} ===")
    try:
        build(config_path, model_override=model, use_api=use_api)
    except Exception as exc:  # noqa: BLE001 — keep the scheduler alive across failures
        print(f"!! Run failed: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Schedule daily digest builds.")
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument(
        "--at", default="07:00", help="Daily build time, HH:MM 24h (default 07:00)."
    )
    parser.add_argument(
        "--no-run-now",
        action="store_true",
        help="Don't build immediately on start; wait for the scheduled time.",
    )
    parser.add_argument(
        "--model", default=None, help="Override the summarizer model from config.yaml."
    )
    parser.add_argument(
        "--no-api",
        action="store_true",
        help="Skip the Claude API and use raw source text on every run.",
    )
    args = parser.parse_args()
    config_path = Path(args.config)
    use_api = not args.no_api

    if not args.no_run_now:
        _job(config_path, args.model, use_api)

    schedule.every().day.at(args.at).do(
        _job, config_path=config_path, model=args.model, use_api=use_api
    )
    print(f"Scheduled daily build at {args.at}. Ctrl-C to stop.")

    while True:
        schedule.run_pending()
        time.sleep(30)


if __name__ == "__main__":
    main()
