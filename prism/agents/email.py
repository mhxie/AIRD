"""Email Agent — Gmail API OAuth2 daily brief delivery."""

from __future__ import annotations

import asyncio
import base64
import email.message
from datetime import datetime
from pathlib import Path

from fastmcp import FastMCP
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..config import PrismConfig
from ..db import Database

# Only need send scope — minimal permissions
SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

mcp = FastMCP("EmailAgent")

_db: Database | None = None
_config: PrismConfig | None = None
_templates_dir: str | None = None


def init(db: Database, config: PrismConfig, templates_dir: str) -> None:
    global _db, _config, _templates_dir
    _db, _config, _templates_dir = db, config, templates_dir


def _get_gmail_credentials() -> Credentials:
    """Load or refresh OAuth2 credentials for Gmail API."""
    assert _config
    ec = _config.email
    token_path = Path(ec.token_path)
    creds_path = Path(ec.credentials_path)

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not creds_path.exists():
                raise FileNotFoundError(
                    f"Gmail credentials not found at {creds_path}. "
                    "Download OAuth2 credentials from Google Cloud Console: "
                    "APIs & Services > Credentials > Create OAuth client ID (Desktop app)"
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
            creds = flow.run_local_server(port=0)

        token_path.write_text(creds.to_json())

    return creds


def _get_jinja_env() -> Environment:
    assert _templates_dir
    return Environment(
        loader=FileSystemLoader(_templates_dir),
        autoescape=select_autoescape(["html"]),
    )


async def _build_brief(date: str | None = None) -> dict:
    """Build brief data for a given date."""
    assert _db
    rows = await _db.get_articles_with_results(days=1)

    brief_items = []
    for article, result_map in rows:
        if article.status not in ("processed", "filtered_in"):
            continue
        brief_items.append({
            "title": article.title,
            "link": article.link,
            "image_url": article.image_url,
            "summary": result_map.get("summarize", ""),
            "takeaways": result_map.get("takeaways", ""),
        })

    return {
        "date": date or datetime.utcnow().strftime("%Y-%m-%d"),
        "items": brief_items,
        "count": len(brief_items),
    }


async def _render_brief(brief_data: dict) -> tuple[str, str]:
    """Render brief to HTML and plain text."""
    env = _get_jinja_env()

    html_template = env.get_template("daily_brief.html")
    html_content = html_template.render(**brief_data)

    txt_template = env.get_template("daily_brief.txt")
    txt_content = txt_template.render(**brief_data)

    return html_content, txt_content


async def _send_email(recipients: list[str], subject: str, html: str, text: str) -> None:
    """Send an email via Gmail API with OAuth2."""
    assert _config
    ec = _config.email

    msg = email.message.EmailMessage()
    msg["From"] = ec.from_address
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()

    # Gmail API calls are synchronous — run in thread pool
    def _do_send():
        creds = _get_gmail_credentials()
        service = build("gmail", "v1", credentials=creds)
        service.users().messages().send(
            userId="me", body={"raw": raw}
        ).execute()

    await asyncio.to_thread(_do_send)


@mcp.tool()
async def send_daily_brief(
    recipients: list[str] | None = None, date: str | None = None
) -> dict:
    """Generate and send the daily brief email."""
    assert _db and _config

    brief_data = await _build_brief(date)
    if not brief_data["items"]:
        return {"sent": False, "reason": "No articles to include"}

    html, text = await _render_brief(brief_data)
    target_recipients = recipients or _config.email.recipients

    if not target_recipients:
        return {"sent": False, "reason": "No recipients configured"}

    subject = f"PRISM Daily Brief — {brief_data['date']} ({brief_data['count']} articles)"

    try:
        await _send_email(target_recipients, subject, html, text)
        await _db.log_email_send(
            ", ".join(target_recipients), brief_data["count"], "sent"
        )
        await _db.log_agent_action("email", "send_daily_brief", f"to={target_recipients}")
        return {"sent": True, "recipients": target_recipients, "articles": brief_data["count"]}
    except Exception as e:
        await _db.log_email_send(
            ", ".join(target_recipients), brief_data["count"], f"error: {e}"
        )
        return {"sent": False, "error": str(e)}


@mcp.tool()
async def preview_brief(date: str | None = None) -> dict:
    """Preview the daily brief without sending."""
    brief_data = await _build_brief(date)
    if not brief_data["items"]:
        return {"preview": "No articles to include."}

    html, text = await _render_brief(brief_data)
    return {"text": text, "html_length": len(html), "articles": brief_data["count"]}


@mcp.tool()
async def send_test_email(recipient: str) -> dict:
    """Send a test email to verify Gmail API OAuth2 configuration."""
    assert _config
    try:
        await _send_email(
            [recipient],
            "PRISM Test Email",
            "<h1>PRISM is working!</h1><p>Your Gmail API configuration is correct.</p>",
            "PRISM is working! Your Gmail API configuration is correct.",
        )
        return {"sent": True, "recipient": recipient}
    except Exception as e:
        return {"sent": False, "error": str(e)}
