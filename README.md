# Email MCP

[![CI](https://github.com/MasterTroll-007/email-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/MasterTroll-007/email-mcp/actions/workflows/ci.yml)

An AI assistant can draft an email. You review the recipient, subject and full message in your
MCP client before the server connects to SMTP. **Demo mode is the default.**

## Try it in a terminal

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run the sample client.
It starts the Python server over stdio and walks through both MCP tools. No mail account is needed.

```sh
git clone https://github.com/MasterTroll-007/email-mcp.git
cd email-mcp
uv run --locked python demo.py
```

```text
DEMO - no email will be sent
From: demo@example.org
To: reviewer@example.com
Subject: Booking service update

Hi Alex,

The booking tests passed. Can you review the release notes?

--- End of email ---
Type SEND to approve this exact message.
> SEND
Demo approved. No SMTP connection was made.
```

Press Enter to decline. The [demo client](demo.py) always launches the server without `--live`.

## How approval works

| Tool | Inputs | Effect |
| --- | --- | --- |
| `create_draft` | `to`, `subject`, `body` | Stores one plain-text draft in memory and returns its ID and mode. |
| `send_approved_email` | `draft_id` | Asks the client for confirmation and attempts delivery at most once for that draft. |

The server uses [MCP form elicitation](https://gofastmcp.com/docs/servers/elicitation) to request
the exact word `SEND`. The send tool accepts only a draft ID. Changing the recipient or text
requires a new draft and a new review. If a draft is replaced while a review is open, the old
approval cannot send the replacement.

**Live delivery on Windows** requires an interactive desktop and Python with Tkinter (Tcl/Tk).
After the client accepts `SEND`, the server opens its own window. Check From, Reply-To if present,
To and Subject above the separately scrollable message body. Only **Send email** permits SMTP.
**Cancel** has initial focus. Cancel, Escape and closing the window all discard the draft.
If the window cannot open, the server also discards the draft without contacting SMTP.
Demo mode and other operating systems use only the client review.

The server consumes the draft before contacting SMTP. If the connection drops after submission,
delivery may have succeeded. Check the mailbox or provider logs before creating another draft.
SMTP acceptance does not guarantee inbox delivery.

## Connect your MCP client

Use a client that supports form elicitation. For clients with an `mcpServers` configuration,
replace the absolute path below with the clone location. On Windows, forward slashes work in
paths such as `C:/projects/email-mcp`.

```json
{
  "mcpServers": {
    "email": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/email-mcp", "run", "--locked", "python", "server.py"]
    }
  }
}
```

Try asking your assistant to draft a note to `reviewer@example.com` and submit it for review.
Check the full preview in the client before approving. The server handles both handshake-era
elicitation and the multi-round flow in MCP 2026-07-28.

## Enable live delivery

Use a dedicated account with implicit TLS on port 465. Provide these variables to the server
through a trusted launcher or secret manager, then append `"--live"` after `"server.py"` in
the argument list. Restart the server and verify the **LIVE** label and sender before approving.

| Variable | Purpose |
| --- | --- |
| `SMTP_HOST` | Provider hostname without a URL scheme or port |
| `SMTP_USER` | Login email address, also used as the sender |
| `SMTP_FROM_NAME` | Optional display name in the review and From header. Leave blank to show only the address. |
| `SMTP_PASSWORD` | SMTP password or provider-issued app password |
| `SMTP_REPLY_TO` | Optional mailbox for replies |

**Trust boundary.** Use one stdio process per user and a client that shows the complete message
as plain text and waits for a person. Outside Windows, a client that fabricates approval can
authorize delivery. On Windows, the client cannot approve the second check through MCP.
An agent with full access as the same OS user could still automate the window, change the server
or access local secrets. Keep credentials out of prompts, tool arguments and version control.

## Development

```sh
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
```

[Tests](tests/test_server.py) use a real MCP client and mock both the Windows dialog and SMTP.
They cover recipient and header validation, approval, cancellation, stale drafts, replay,
uncertain delivery and a subprocess round trip in demo mode.
[CI](.github/workflows/ci.yml) runs on Linux and Windows.
