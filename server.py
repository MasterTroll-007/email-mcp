"""A single-user email MCP server over stdio. Live SMTP is opt-in."""

import argparse
import asyncio
import os
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from uuid import uuid4

from email_validator import EmailNotValidError, validate_email
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from mcp_types import ElicitRequest, ElicitRequestFormParams, ElicitResult, InputRequiredResult
from mcp_types.version import MODERN_PROTOCOL_VERSIONS


def mailbox(value: str) -> str:
    """Only one bare mailbox. Keep the SMTP envelope and displayed address identical."""
    try:
        return validate_email(value, check_deliverability=False, allow_smtputf8=False).ascii_email
    except EmailNotValidError:
        raise ToolError("Expected one email address without a display name.") from None


@dataclass(frozen=True)
class Draft:
    to: str
    subject: str
    body: str
    id: str = field(default_factory=lambda: uuid4().hex)
    review_id: str = field(default_factory=lambda: uuid4().hex)


async def approve(ctx: Context, draft: Draft, preview: str) -> bool | InputRequiredResult:
    """Ask the client, never the tool caller, for approval of this exact draft."""
    if ctx.request_context.protocol_version in MODERN_PROTOCOL_VERSIONS:
        if ctx.input_responses is None:
            params = ElicitRequestFormParams(
                message=preview,
                requested_schema={
                    "type": "object",
                    "properties": {"value": {"type": "string", "title": "Type SEND to confirm"}},
                    "required": ["value"],
                },
            )
            return InputRequiredResult(
                input_requests={"review": ElicitRequest(params=params)},
                request_state=draft.review_id,
            )
        answer = ctx.input_responses.get("review")
        return (
            ctx.request_state == draft.review_id
            and isinstance(answer, ElicitResult)
            and answer.action == "accept"
            and answer.content == {"value": "SEND"}
        )

    answer = await ctx.elicit(preview, response_type=str, response_title="Type SEND to confirm")
    return answer.action == "accept" and answer.data == "SEND"


def make_server(
    sender: str = "demo@example.org",
    reply_to: str | None = None,
    deliver: Callable[[EmailMessage], None] | None = None,
    *,
    sender_name: str = "",
) -> FastMCP:
    server = FastMCP("Email MCP", mask_error_details=True, strict_input_validation=True)
    from_header = Address(display_name=sender_name.strip(), addr_spec=mailbox(sender))
    reply_to = mailbox(reply_to) if reply_to else None
    pending: Draft | None = None

    @server.tool
    async def create_draft(to: str, subject: str, body: str) -> dict[str, str]:
        """Prepare one plain-text email. Replaces any unsent draft in this session."""
        nonlocal pending
        body = body.replace("\r\n", "\n")
        if not subject.strip() or len(subject) > 200 or not subject.isprintable():
            raise ToolError("Use a single-line subject of 1–200 printable characters.")
        if not body.strip() or len(body) > 8000 or not body.replace("\n", "").isprintable():
            raise ToolError("Use a plain-text body of 1–8000 characters without control codes.")
        pending = Draft(mailbox(to), subject, body)
        return {"draft_id": pending.id, "mode": "demo" if deliver is None else "live"}

    @server.tool(annotations={"destructiveHint": True, "openWorldHint": True})
    async def send_approved_email(draft_id: str, ctx: Context) -> str | InputRequiredResult:
        """Show the draft to the user. Attempt delivery once, only after explicit approval."""
        nonlocal pending
        draft = pending
        if draft is None or draft.id != draft_id:
            raise ToolError("Draft missing or already used. Create a new draft.")

        mode = "DEMO - no email will be sent" if deliver is None else "LIVE - send one email"
        reply = f"Reply-To: {reply_to}\n" if reply_to else ""
        preview = (
            f"{mode}\nFrom: {from_header}\n{reply}To: {draft.to}\nSubject: {draft.subject}\n\n"
            f"{draft.body}\n\n--- End of email ---\nType SEND to approve this exact message."
        )
        decision = await approve(ctx, draft, preview)
        if isinstance(decision, InputRequiredResult):
            return decision

        # A concurrent call may have replaced or consumed this draft during review.
        if pending is not draft:
            raise ToolError("Draft changed during review. Nothing sent by this call.")
        pending = None
        if not decision:
            return "Not approved. Draft discarded."
        if deliver is None:
            return "Demo approved. No SMTP connection was made."

        message = EmailMessage()
        message["From"] = from_header
        message["To"] = draft.to
        if reply_to:
            message["Reply-To"] = reply_to
        message["Subject"] = draft.subject
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain=from_header.domain)
        message.set_content(draft.body)
        try:
            await asyncio.to_thread(deliver, message)
        except (OSError, UnicodeError):
            raise ToolError("Delivery unconfirmed. Check the mailbox before retrying.") from None
        return "Accepted by the SMTP server."

    return server


def live_server() -> FastMCP:
    host = os.getenv("SMTP_HOST")
    sender = os.getenv("SMTP_USER")
    name = os.getenv("SMTP_FROM_NAME", "")
    password = os.getenv("SMTP_PASSWORD")
    if not host or not sender or not password:
        raise SystemExit("--live requires SMTP_HOST, SMTP_USER and SMTP_PASSWORD")
    if not name.isprintable():
        raise SystemExit("SMTP_FROM_NAME must be a single line of printable text")

    def deliver(message: EmailMessage) -> None:
        tls = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, 465, context=tls, timeout=20) as smtp:
            smtp.login(sender, password)
            smtp.send_message(message)

    return make_server(sender, os.getenv("SMTP_REPLY_TO"), deliver, sender_name=name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Enable SMTP delivery after approval")
    server = live_server() if parser.parse_args().live else make_server()
    server.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
