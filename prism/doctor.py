"""Config validation and setup diagnostics for PRISM."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .config import LLMClient, PrismConfig
from .schedule_utils import parse_email_time

KNOWN_PROCESSORS = {"summarize", "takeaways"}


@dataclass
class DoctorIssue:
    level: str
    message: str
    fix: str | None = None


def _is_placeholder(value: str) -> bool:
    stripped = value.strip()
    return stripped in {
        "",
        "sk-...",
        "your-email@gmail.com",
        "you@gmail.com",
    }


def _is_valid_web_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _add_ok(results: list[str], message: str) -> None:
    results.append(message)


def _check_config_path(config_path: str, issues: list[DoctorIssue], passed: list[str]) -> None:
    path = Path(config_path)
    if path.exists():
        _add_ok(passed, f"Config file found at `{path}`.")
    else:
        issues.append(
            DoctorIssue(
                "error",
                f"Config file `{path}` does not exist.",
                "Copy `config.example.json` to `config.json` and fill in your settings.",
            )
        )


def _check_sources(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    enabled_source_count = 0

    for source_name, source_config in (
        ("rss", config.sources.rss),
        ("web", config.sources.web),
    ):
        if not source_config.enabled:
            continue

        enabled_source_count += 1
        if not source_config.urls:
            issues.append(
                DoctorIssue(
                    "error",
                    f"`sources.{source_name}.enabled` is true but no URLs are configured.",
                    f"Add one or more URLs to `sources.{source_name}.urls` or disable that source.",
                )
            )
            continue

        invalid_urls = [url for url in source_config.urls if not _is_valid_web_url(url)]
        if invalid_urls:
            issues.append(
                DoctorIssue(
                    "error",
                    f"`sources.{source_name}.urls` contains invalid URL(s): {', '.join(invalid_urls[:3])}",
                    "Use full `http://` or `https://` URLs.",
                )
            )
        else:
            _add_ok(
                passed,
                f"`sources.{source_name}` is enabled with {len(source_config.urls)} URL(s).",
            )

    if enabled_source_count == 0:
        issues.append(
            DoctorIssue(
                "error",
                "No sources are enabled.",
                "Enable `sources.rss` or `sources.web` and add at least one URL.",
            )
        )


def _check_llm(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    if _is_placeholder(config.llm.api_key):
        issues.append(
            DoctorIssue(
                "error",
                "`llm.api_key` is missing or still set to a placeholder.",
                "Set `llm.api_key` to a valid API key before running scrape, processing, chat, or clustering.",
            )
        )
    else:
        _add_ok(passed, "LLM API key is configured.")

    if not config.filtering.interest_tags:
        issues.append(
            DoctorIssue(
                "warning",
                "`filtering.interest_tags` is empty.",
                "Add some tags if you want PRISM to filter for your interests instead of returning broad results.",
            )
        )
    else:
        _add_ok(passed, f"Filtering has {len(config.filtering.interest_tags)} interest tag(s).")

    if config.filtering.batch_size <= 0:
        issues.append(
            DoctorIssue(
                "error",
                "`filtering.batch_size` must be greater than 0.",
                "Set a positive batch size such as `30`.",
            )
        )


def _check_processors(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    if not config.processors.enabled:
        issues.append(
            DoctorIssue(
                "warning",
                "No processors are enabled.",
                "Add processors like `summarize` or `takeaways` if you want generated outputs.",
            )
        )
        return

    unknown = [name for name in config.processors.enabled if name not in KNOWN_PROCESSORS]
    if unknown:
        issues.append(
            DoctorIssue(
                "error",
                f"Unknown processor(s) configured: {', '.join(unknown)}.",
                f"Use supported processors: {', '.join(sorted(KNOWN_PROCESSORS))}.",
            )
        )
    else:
        _add_ok(
            passed,
            f"Processors configured: {', '.join(config.processors.enabled)}.",
        )

    if config.processors.process_size <= 0:
        issues.append(
            DoctorIssue(
                "error",
                "`processors.process_size` must be greater than 0.",
                "Set a positive concurrency value such as `8`.",
            )
        )


def _check_schedule(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    if config.schedule.scrape_interval_hours <= 0:
        issues.append(
            DoctorIssue(
                "error",
                "`schedule.scrape_interval_hours` must be greater than 0.",
                "Set a positive interval such as `4`.",
            )
        )
    else:
        _add_ok(
            passed,
            f"Scrape interval is set to every {config.schedule.scrape_interval_hours} hour(s).",
        )

    try:
        parse_email_time(config.schedule.daily_email_time)
        _add_ok(passed, f"Daily email time `{config.schedule.daily_email_time}` is valid.")
    except Exception as exc:
        issues.append(
            DoctorIssue(
                "error",
                f"`schedule.daily_email_time` is invalid: {exc}.",
                "Use `HH:MM` 24-hour format, for example `08:00`.",
            )
        )

    try:
        ZoneInfo(config.schedule.timezone)
        _add_ok(passed, f"Timezone `{config.schedule.timezone}` is valid.")
    except Exception:
        issues.append(
            DoctorIssue(
                "error",
                f"`schedule.timezone` is invalid: `{config.schedule.timezone}`.",
                "Use an IANA timezone such as `America/Los_Angeles` or `UTC`.",
            )
        )


def _check_email(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    recipients = config.email.recipients
    placeholder_recipients = [recipient for recipient in recipients if _is_placeholder(recipient)]
    wants_email = bool(recipients)

    if wants_email:
        if placeholder_recipients:
            issues.append(
                DoctorIssue(
                    "error",
                    "`email.recipients` still contains placeholder address values.",
                    "Replace placeholder addresses with the real recipients for your daily brief.",
                )
            )
        else:
            _add_ok(passed, f"Email has {len(recipients)} recipient(s) configured.")
    else:
        issues.append(
            DoctorIssue(
                "warning",
                "`email.recipients` is empty.",
                "Add recipients if you want daily brief delivery.",
            )
        )

    if wants_email and _is_placeholder(config.email.from_address):
        issues.append(
            DoctorIssue(
                "error",
                "`email.from_address` is missing or still set to a placeholder.",
                "Set it to the Gmail address that will send the brief.",
            )
        )
    elif wants_email and not config.email.from_address.strip():
        issues.append(
            DoctorIssue(
                "error",
                "`email.from_address` is empty.",
                "Set it to the Gmail address that will send the brief.",
            )
        )
    elif config.email.from_address.strip():
        _add_ok(passed, f"Email sender is set to `{config.email.from_address}`.")

    credentials_path = Path(config.email.credentials_path)
    if credentials_path.exists():
        _add_ok(passed, f"Gmail OAuth credentials file found at `{credentials_path}`.")
    elif wants_email:
        issues.append(
            DoctorIssue(
                "error",
                f"Gmail OAuth credentials file not found at `{credentials_path}`.",
                "Download a Desktop App OAuth client JSON from Google Cloud and save it at that path.",
            )
        )
    else:
        issues.append(
            DoctorIssue(
                "warning",
                f"Gmail OAuth credentials file not found at `{credentials_path}`.",
                "This is only required if you want to use email delivery.",
            )
        )

    token_path = Path(config.email.token_path)
    if token_path.exists():
        _add_ok(passed, f"Gmail token file found at `{token_path}`.")
    else:
        issues.append(
            DoctorIssue(
                "warning",
                f"Gmail token file not found at `{token_path}`.",
                "This is normal before the first successful `uv run python -m prism --mode email-test`.",
            )
        )


def _check_storage(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    db_path = Path(config.storage.db_path)
    parent = db_path.parent if db_path.parent != Path("") else Path(".")
    if not parent.exists():
        issues.append(
            DoctorIssue(
                "error",
                f"Database directory `{parent}` does not exist.",
                "Create the directory or point `storage.db_path` to an existing location.",
            )
        )
        return

    try:
        with tempfile.NamedTemporaryFile(dir=parent, prefix=".prism-write-test-", delete=True):
            pass
    except Exception:
        issues.append(
            DoctorIssue(
                "error",
                f"Database directory `{parent}` is not writable.",
                "Choose a writable location for `storage.db_path`.",
            )
        )
        return

    _add_ok(passed, f"Database path `{db_path}` is writable.")

    if config.storage.max_article_age_days <= 0:
        issues.append(
            DoctorIssue(
                "error",
                "`storage.max_article_age_days` must be greater than 0.",
                "Set a positive retention period such as `90`.",
            )
        )


def _check_server(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    if not (1 <= config.server.port <= 65535):
        issues.append(
            DoctorIssue(
                "error",
                f"`server.port` is out of range: {config.server.port}.",
                "Use a port between `1` and `65535`.",
            )
        )
    else:
        _add_ok(passed, f"Server port `{config.server.port}` is valid.")


async def _run_live_llm_check(config: PrismConfig, issues: list[DoctorIssue], passed: list[str]) -> None:
    if _is_placeholder(config.llm.api_key):
        return

    llm = LLMClient(config.llm)
    try:
        response = await llm.complete(
            system="Reply with exactly OK.",
            user="Reply with exactly OK.",
            model=config.processors.model,
            max_tokens=8,
        )
        _add_ok(passed, f"Live LLM check succeeded using model `{config.processors.model}`.")
        if response.strip().upper() != "OK":
            issues.append(
                DoctorIssue(
                    "warning",
                    f"Live LLM check returned `{response.strip()}` instead of `OK`.",
                    "The API is reachable, but the model did not follow the exact response instruction.",
                )
            )
    except Exception as exc:
        issues.append(
            DoctorIssue(
                "error",
                f"Live LLM check failed: {exc}",
                "Verify `llm.api_key`, model names, account access, and network connectivity.",
            )
        )
    finally:
        await llm.close()


async def run_doctor(config: PrismConfig, config_path: str, live: bool = False) -> int:
    """Run local configuration checks and optional live connectivity checks."""
    issues: list[DoctorIssue] = []
    passed: list[str] = []

    _check_config_path(config_path, issues, passed)
    _check_sources(config, issues, passed)
    _check_llm(config, issues, passed)
    _check_processors(config, issues, passed)
    _check_schedule(config, issues, passed)
    _check_email(config, issues, passed)
    _check_storage(config, issues, passed)
    _check_server(config, issues, passed)

    if live:
        await _run_live_llm_check(config, issues, passed)

    errors = [issue for issue in issues if issue.level == "error"]
    warnings = [issue for issue in issues if issue.level == "warning"]

    print("PRISM setup doctor")
    print(f"Config: {config_path}")
    print(f"Live checks: {'enabled' if live else 'disabled'}")

    if passed:
        print("\nPassed checks:")
        for item in passed:
            print(f"- {item}")

    if warnings:
        print("\nWarnings:")
        for issue in warnings:
            print(f"- {issue.message}")
            if issue.fix:
                print(f"  Fix: {issue.fix}")

    if errors:
        print("\nErrors:")
        for issue in errors:
            print(f"- {issue.message}")
            if issue.fix:
                print(f"  Fix: {issue.fix}")
        print("\nStatus: NOT READY")
        return 1

    print("\nStatus: READY")
    if not live:
        print("Tip: run `uv run python -m prism --mode doctor --live` for a live LLM check.")
    print("Tip: run `uv run python -m prism --mode email-test` to complete Gmail setup and send a real test email.")
    return 0
