"""FastMCP gateway — mount all agent servers into a composite."""

from __future__ import annotations

from pathlib import Path

from fastmcp import FastMCP

from .agents import chat, email, memory, preference, processor, scraper
from .config import LLMClient, PrismConfig, load_config
from .db import Database
from .sources.web import close_shared_client

TEMPLATES_DIR = str(Path(__file__).parent / "templates")


async def create_app(config: PrismConfig | None = None) -> FastMCP:
    """Create and initialize the PRISM MCP gateway."""
    if config is None:
        config = load_config()

    # Initialize shared resources
    db = Database(config.storage.db_path)
    await db.connect()

    llm = LLMClient(config.llm)
    llm.attach_cache(db)

    # Seed interest profile from config (idempotent)
    await db.seed_interests_from_config(
        config.filtering.interest_tags,
        config.filtering.noise_tags,
    )

    # Initialize all agents
    scraper.init(db, config, llm)
    processor.init(db, config, llm)
    chat.init(db, config, llm)
    memory.init(db, config, llm)
    preference.init(db, config, llm)
    email.init(db, config, TEMPLATES_DIR)

    # Create composite MCP server
    gateway = FastMCP("PRISM")
    gateway.mount("scraper", scraper.mcp)
    gateway.mount("processor", processor.mcp)
    gateway.mount("chat", chat.mcp)
    gateway.mount("memory", memory.mcp)
    gateway.mount("preference", preference.mcp)
    gateway.mount("email", email.mcp)

    # Store refs for cleanup
    gateway._prism_db = db
    gateway._prism_llm = llm
    gateway._prism_config = config

    return gateway


async def shutdown_app(app: FastMCP) -> None:
    """Close shared PRISM resources created for the MCP app."""
    db = getattr(app, "_prism_db", None)
    llm = getattr(app, "_prism_llm", None)

    await close_shared_client()
    if llm is not None:
        await llm.close()
    if db is not None:
        await db.close()
