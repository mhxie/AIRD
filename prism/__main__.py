"""Entry point for `python -m prism`."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .config import load_config
from pydantic import ValidationError


def main() -> None:
    parser = argparse.ArgumentParser(description="PRISM — Personal Research & Information Stream Manager")
    parser.add_argument("--config", default="config.json", help="Path to config file")
    parser.add_argument("--mode", choices=["server", "run", "scrape", "email-test", "doctor"], default="server",
                        help="Run mode: server (MCP gateway), run (one-shot scrape+process), scrape (fetch only), email-test, doctor")
    parser.add_argument("--host", default=None, help="Server host")
    parser.add_argument("--port", type=int, default=None, help="Server port")
    parser.add_argument("--live", action="store_true", help="Enable live connectivity checks for doctor mode")
    args = parser.parse_args()

    config = _load_config_or_exit(args.config)
    if args.host:
        config.server.host = args.host
    if args.port:
        config.server.port = args.port

    if args.mode == "server":
        asyncio.run(_run_server(config))
    elif args.mode == "run":
        asyncio.run(_run_once(config))
    elif args.mode == "scrape":
        asyncio.run(_run_scrape(config))
    elif args.mode == "email-test":
        asyncio.run(_run_email_test(config))
    elif args.mode == "doctor":
        raise SystemExit(asyncio.run(_run_doctor(config, args.config, args.live)))


def _load_config_or_exit(config_path: str):
    try:
        return load_config(config_path)
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON in `{config_path}`: {exc}")
        raise SystemExit(1)
    except ValidationError as exc:
        print(f"Invalid config in `{config_path}`:")
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"])
            print(f"- {location}: {error['msg']}")
        raise SystemExit(1)


async def _run_server(config) -> None:
    """Start the MCP gateway server with scheduling."""
    from .orchestrator import create_scheduler
    from .server import create_app, shutdown_app

    app = await create_app(config)
    scheduler = create_scheduler(config)

    scheduler.start()
    print(f"PRISM server starting on {config.server.host}:{config.server.port}")
    print("Scheduler running with configured jobs.")
    try:
        await app.run_async(
            transport="streamable-http",
            host=config.server.host,
            port=config.server.port,
        )
    finally:
        scheduler.shutdown()
        await shutdown_app(app)


async def _run_once(config) -> None:
    """One-shot: scrape, filter, process, then exit."""
    from .server import create_app, shutdown_app
    from .agents import scraper, processor

    app = await create_app(config)
    try:
        print("Running scrape pipeline...")
        result = await scraper.run_scrape_pipeline()
        print(f"Scrape: {result}")

        print("Running all processors...")
        result = await processor.run_all_processors()
        print(f"Process: {result}")
        print("Done.")
    finally:
        await shutdown_app(app)


async def _run_scrape(config) -> None:
    """One-shot: scrape only."""
    from .server import create_app, shutdown_app
    from .agents import scraper

    app = await create_app(config)
    try:
        result = await scraper.run_scrape_pipeline()
        print(f"Scrape result: {result}")
    finally:
        await shutdown_app(app)


async def _run_email_test(config) -> None:
    """Send a test email."""
    from .server import create_app, shutdown_app
    from .agents import email

    app = await create_app(config)
    try:
        if not config.email.recipients:
            print("No recipients configured in config.json")
            sys.exit(1)
        result = await email.send_test_email(config.email.recipients[0])
        print(f"Email test: {result}")
    finally:
        await shutdown_app(app)


async def _run_doctor(config, config_path: str, live: bool) -> int:
    """Validate local setup and optionally run live checks."""
    from .doctor import run_doctor

    return await run_doctor(config, config_path, live=live)


if __name__ == "__main__":
    main()
