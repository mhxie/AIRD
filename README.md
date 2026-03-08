# PRISM — Personal Research & Information Stream Manager

PRISM is a multi-agent system that scrapes, filters, processes, and delivers content from RSS feeds and web sources. It uses LLM-powered filtering and pluggable processing templates (summarization, key takeaways, etc.), stores everything in SQLite with full-text search, and can deliver daily briefs via email.

Built on [FastMCP](https://github.com/jlowin/fastmcp) — every capability is exposed as an MCP tool.

## Features

- **Pluggable sources** — RSS/Atom feeds and web page scraping, extensible via `SourceAdapter` protocol
- **LLM interest filtering** — filter articles by interest/noise tags using configurable models
- **Pluggable processors** — summarize, extract takeaways, or add your own template
- **Persistent LLM cache** — reuse processor outputs for identical content/model/prompt combinations
- **SQLite with FTS5** — full-text search, WAL mode, auto-synced search index
- **RAG Q&A** — ask questions over your stored articles
- **Topic clustering** — LLM-driven grouping of related articles
- **Email delivery** — daily HTML/plain-text briefs via Gmail API (OAuth2)
- **Scheduled operation** — APScheduler runs scrape/process/email/maintenance on cron
- **MCP gateway** — all agents mountable as a composite FastMCP server

## Architecture

```
Sources (pluggable)              Processors (pluggable)
┌─────────┐ ┌──────────┐        ┌────────────┐ ┌────────────┐
│   RSS   │ │Web Scrape│        │ Summarize  │ │ Takeaways  │
└────┬────┘ └────┬─────┘        └─────┬──────┘ └─────┬──────┘
     └─────┬─────┘                    └───┬───────────┘
           ▼                              ▼
    ┌─────────────┐  ┌──────────┐  ┌───────────┐  ┌──────────┐
    │   Scraper   │→ │  Filter  │→ │ Processor │→ │ Delivery │
    │   Agent     │  │  (LLM)   │  │  Agent    │  │  Agent   │
    └─────────────┘  └──────────┘  └───────────┘  └──────────┘
           │              │              │              │
           └──────────────┴──────────────┴──────────────┘
                              ▼
                    ┌──────────────────┐
                    │ SQLite (WAL+FTS5)│
                    └──────────────────┘
```

## Getting Started

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)

### Installation

```bash
git clone https://github.com/your-github/prism.git
cd prism
uv sync
```

### Configuration

```bash
cp config.example.json config.json
# Edit config.json with your settings

# Validate your setup after editing
uv run python -m prism --mode doctor

# Optional: also verify the LLM API/model with a live request
uv run python -m prism --mode doctor --live
```

See `config.example.json` for all options. Key fields:

- `sources.rss.urls` — RSS feed URLs to scrape
- `filtering.interest_tags` / `noise_tags` — LLM filtering criteria
- `processors.enabled` — which processors to run (`"summarize"`, `"takeaways"`)
- `processors.model` — LLM model (default: `gpt-5-mini`)
- `llm.api_key` — your OpenAI API key
- `email.recipients` — daily brief recipients

### Gmail Setup (OAuth2)

PRISM uses the Gmail API with OAuth2 — no passwords stored, minimal scope (`gmail.send` only).

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a project (or use existing), enable the **Gmail API**
3. Go to **APIs & Services > Credentials > Create Credentials > OAuth client ID**
4. Select **Desktop app**, download the JSON
5. Save it as `credentials.json` in the project root
6. On first run of `--mode email-test`, a browser window opens for one-time OAuth consent
7. A `token.json` is saved locally and auto-refreshes — no re-auth needed

Both `credentials.json` and `token.json` are gitignored.

### Usage

```bash
# Validate config and show setup feedback
uv run python -m prism --mode doctor

# Validate config and perform a live LLM check
uv run python -m prism --mode doctor --live

# Start the MCP server with scheduled jobs
uv run python -m prism

# One-shot: scrape + filter + process, then exit
uv run python -m prism --mode run

# Scrape only
uv run python -m prism --mode scrape

# Send a test email
uv run python -m prism --mode email-test
```

`doctor` reports actionable errors and warnings for common setup issues like missing API keys, invalid feed URLs, missing Gmail OAuth files, bad schedule values, or an unwritable database path.

## MCP Tools

PRISM exposes 24 tools across 6 agents:

| Agent | Tools |
|-------|-------|
| **Scraper** | `fetch_sources`, `filter_articles`, `run_scrape_pipeline`, `get_scrape_status` |
| **Processor** | `process_articles`, `run_all_processors`, `list_processors`, `get_processing_status` |
| **Chat** | `search_articles`, `ask_question`, `get_recent`, `get_topic_summary` |
| **Preference** | `get_profile`, `evolve_interests`, `analyze_needs`, `add_interest`, `remove_interest` |
| **Memory** | `compact_memory`, `cluster_topics`, `prune_old`, `get_stats` |
| **Email** | `send_daily_brief`, `preview_brief`, `send_test_email` |

## Project Structure

```
prism/
├── __main__.py          # CLI entry point
├── config.py            # Pydantic config + LLM client
├── models.py            # Article, ProcessedResult, TopicCluster
├── db.py                # SQLite: schema, CRUD, FTS5
├── sources/             # Pluggable source adapters
│   ├── rss.py           # RSS/Atom via feedparser
│   └── web.py           # Web scraping via httpx
├── processors/          # Pluggable processing templates
│   ├── summarize.py     # Concise summary
│   └── takeaways.py     # Bullet-point key takeaways
├── agents/              # MCP agent servers
│   ├── scraper.py       # Fetch + dedup + filter
│   ├── processor.py     # Run templates on articles
│   ├── chat.py          # RAG Q&A
│   ├── preference.py    # Evolve interest profile from chat
│   ├── memory.py        # Compact, cluster, prune
│   └── email.py         # Gmail API delivery
├── core/
│   ├── filtering.py     # LLM interest filtering
│   └── html_utils.py    # HTML cleaning
├── orchestrator.py      # APScheduler jobs
├── server.py            # FastMCP composite gateway
└── templates/           # Jinja2 email templates
```

## Contributing

Contributions welcome — open an issue or submit a pull request.

## License

Released under the MIT License. See LICENSE for details.
