import asyncio
import smtplib
import ssl
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError

import server
from server import live_server

MAIL = {"to": "alex@example.com", "subject": "Zpráva", "body": "Hello,\n\nDíky!"}
SERVER = Path(__file__).resolve().parents[1] / "server.py"


@pytest.fixture(autouse=True)
def confirm_windows(monkeypatch):
    # Exercise the Windows path on both CI platforms without opening a window.
    confirm = MagicMock(return_value=True)
    monkeypatch.setattr(server, "IS_WINDOWS", True)
    monkeypatch.setattr(server, "confirm_windows", confirm)
    return confirm


@pytest.fixture(autouse=True)
def smtp(monkeypatch):
    # No test should need a real account or a connection to a mail provider.
    monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
    monkeypatch.setenv("SMTP_USER", "sender@example.org")
    monkeypatch.delenv("SMTP_FROM_NAME", raising=False)
    monkeypatch.setenv("SMTP_PASSWORD", "test-only")
    monkeypatch.setenv("SMTP_REPLY_TO", "replies@example.org")
    connection = MagicMock()
    connection.return_value.__enter__.return_value = connection.return_value
    monkeypatch.setattr(smtplib, "SMTP_SSL", connection)
    return connection


async def approve(*args):
    return ElicitResult(action="accept", content={"value": "SEND"})


async def draft(client, **changes):
    result = await client.call_tool("create_draft", MAIL | changes)
    return {"draft_id": result.data["draft_id"]}


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
@pytest.mark.parametrize("name", [None, "Nováková, Alice"])
async def test_review_matches_delivery_and_cannot_be_replayed(
    smtp, confirm_windows, monkeypatch, mode, name
):
    if name:
        monkeypatch.setenv("SMTP_FROM_NAME", name)
    previews = []

    async def review(message, *args):
        confirm_windows.assert_not_called()
        previews.append(message)
        return await approve()

    def confirm(headers, body):
        assert len(previews) == 1
        smtp.assert_not_called()
        return True

    confirm_windows.side_effect = confirm
    async with Client(live_server(), mode=mode, elicitation_handler=review) as client:
        ref = await draft(client)
        smtp.assert_not_called()
        result = await client.call_tool("send_approved_email", ref)
        assert result.data == "Accepted by the SMTP server."
        with pytest.raises(ToolError):
            await client.call_tool("send_approved_email", ref)

    assert len(previews) == 1
    smtp.assert_called_once()
    assert smtp.call_args.args == ("smtp.example.org", 465)
    assert smtp.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    smtp.return_value.login.assert_called_once_with("sender@example.org", "test-only")
    smtp.return_value.send_message.assert_called_once()
    message = smtp.return_value.send_message.call_args.args[0]
    headers = {
        "From": '"Nováková, Alice" <sender@example.org>' if name else "sender@example.org",
        "Reply-To": "replies@example.org",
        "To": MAIL["to"],
        "Subject": MAIL["subject"],
    }
    confirm_windows.assert_called_once_with(
        "\n".join(f"{key}: {value}" for key, value in headers.items()), MAIL["body"]
    )
    for header, value in headers.items():
        assert message[header] == value
        assert f"{header}: {value}\n" in previews[0]
    assert MAIL["body"] in previews[0]
    assert message.get_content() == MAIL["body"] + "\n"
    assert message.get_all("Cc") is None and message.get_all("Bcc") is None


def test_sender_name_rejects_header_injection(monkeypatch, smtp):
    monkeypatch.setenv("SMTP_FROM_NAME", "Alice\r\nBcc: other@example.org")
    with pytest.raises(SystemExit, match="SMTP_FROM_NAME"):
        live_server()
    smtp.assert_not_called()


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
@pytest.mark.parametrize("action", ["decline", "cancel", "wrong word"])
async def test_approval_is_explicit(smtp, confirm_windows, mode, action):
    async def reject(*args):
        if action == "wrong word":
            return ElicitResult(action="accept", content={"value": "yes"})
        return ElicitResult(action=action)

    async with Client(live_server(), mode=mode, elicitation_handler=reject) as client:
        ref = await draft(client)
        result = await client.call_tool("send_approved_email", ref)
        assert "Not approved" in result.data
        with pytest.raises(ToolError):
            await client.call_tool("send_approved_email", ref)
    confirm_windows.assert_not_called()
    smtp.assert_not_called()


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
@pytest.mark.parametrize("unavailable", [False, True])
async def test_windows_confirmation_fails_closed(
    smtp, confirm_windows, monkeypatch, mode, unavailable, caplog
):
    monkeypatch.delenv("SMTP_REPLY_TO")
    body = "To: other@example.org\nPrivate text".ljust(8000, "x")
    confirm_windows.return_value = False
    if unavailable:
        confirm_windows.side_effect = ImportError("private detail")

    async with Client(live_server(), mode=mode, elicitation_handler=approve) as client:
        ref = await draft(client, body=body)
        if unavailable:
            with pytest.raises(ToolError, match="confirmation unavailable") as error:
                await client.call_tool("send_approved_email", ref)
            assert "private detail" not in str(error.value)
        else:
            result = await client.call_tool("send_approved_email", ref)
            assert "Not approved" in result.data
        with pytest.raises(ToolError):
            await client.call_tool("send_approved_email", ref)
    confirm_windows.assert_called_once_with(
        f"From: sender@example.org\nTo: {MAIL['to']}\nSubject: {MAIL['subject']}", body
    )
    assert "private detail" not in caplog.text and "Private text" not in caplog.text
    smtp.assert_not_called()


async def test_demo_skips_windows_confirmation(smtp, confirm_windows):
    async with Client(server.make_server(), elicitation_handler=approve) as client:
        result = await client.call_tool("send_approved_email", await draft(client))
        assert result.data == "Demo approved. No SMTP connection was made."
    confirm_windows.assert_not_called()
    smtp.assert_not_called()


async def test_non_windows_needs_only_client_approval(smtp, confirm_windows, monkeypatch):
    monkeypatch.setattr(server, "IS_WINDOWS", False)
    async with Client(live_server(), elicitation_handler=approve) as client:
        result = await client.call_tool("send_approved_email", await draft(client))
        assert result.data == "Accepted by the SMTP server."
    confirm_windows.assert_not_called()
    smtp.assert_called_once()


async def test_no_confirmation_support_means_no_delivery(smtp):
    async with Client(live_server(), mode="legacy") as client:
        with pytest.raises(ToolError):
            await client.call_tool("send_approved_email", await draft(client))
    smtp.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"to": "a@example.org, b@example.org"},
        {"to": "alex@example.org\r\nBcc: other@example.org"},
        {"subject": "Hello\nBcc: other@example.org"},
        {"subject": "Hidden\u202eaddress"},
        {"body": "   "},
        {"body": "A" * 8001},
    ],
)
async def test_reject_unsafe_draft(change, smtp):
    async with Client(live_server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool("create_draft", MAIL | change)
    smtp.assert_not_called()


async def test_agent_cannot_supply_approval_or_edit_at_send_time(smtp):
    async with Client(live_server(), elicitation_handler=approve) as client:
        ref = await draft(client)
        for extra in ({"approved": True}, {"to": "other@example.com"}, {"body": "changed"}):
            with pytest.raises(ToolError):
                await client.call_tool("send_approved_email", ref | extra)
    smtp.assert_not_called()


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_replacement_during_review_invalidates_old_approval(smtp, confirm_windows, mode):
    started, resume = asyncio.Event(), asyncio.Event()

    async def wait_for_user(*args):
        started.set()
        await resume.wait()
        return await approve()

    async with Client(live_server(), mode=mode, elicitation_handler=wait_for_user) as client:
        ref = await draft(client)
        sending = asyncio.create_task(client.call_tool("send_approved_email", ref))
        try:
            async with asyncio.timeout(5):
                await started.wait()
                await client.call_tool("create_draft", MAIL | {"body": "New version"})
        finally:
            resume.set()
        with pytest.raises(ToolError):
            await sending
    confirm_windows.assert_not_called()
    smtp.assert_not_called()


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_replacement_during_windows_confirmation(smtp, confirm_windows, mode):
    loop = asyncio.get_running_loop()
    started, resume = asyncio.Event(), threading.Event()

    def wait_for_user(*args):
        loop.call_soon_threadsafe(started.set)
        return resume.wait(5)

    async def review(message, *args):
        if "New version" in message:
            return ElicitResult(action="decline")
        return await approve()

    confirm_windows.side_effect = wait_for_user
    async with Client(live_server(), mode=mode, elicitation_handler=review) as client:
        ref = await draft(client)
        sending = asyncio.create_task(client.call_tool("send_approved_email", ref))
        try:
            async with asyncio.timeout(5):
                await started.wait()
                with pytest.raises(ToolError):
                    await client.call_tool("send_approved_email", ref)
                replacement = await draft(client, body="New version")
                await client.call_tool("send_approved_email", replacement)
        finally:
            resume.set()
        with pytest.raises(ToolError):
            await sending
    confirm_windows.assert_called_once()
    smtp.assert_not_called()


async def test_uncertain_smtp_result_is_consumed_and_sanitized(smtp):
    smtp.return_value.send_message.side_effect = smtplib.SMTPServerDisconnected("private detail")
    async with Client(live_server(), elicitation_handler=approve) as client:
        ref = await draft(client)
        with pytest.raises(ToolError, match="Delivery unconfirmed") as error:
            await client.call_tool("send_approved_email", ref)
        assert "private detail" not in str(error.value)
        with pytest.raises(ToolError):
            await client.call_tool("send_approved_email", ref)
    smtp.return_value.send_message.assert_called_once()


async def test_demo_over_stdio():
    transport = StdioTransport(sys.executable, [str(SERVER)])
    async with Client(transport, elicitation_handler=approve) as client:
        tools = {tool.name: tool.input_schema for tool in await client.list_tools()}
        assert set(tools) == {"create_draft", "send_approved_email"}
        assert set(tools["send_approved_email"]["properties"]) == {"draft_id"}
        result = await client.call_tool("send_approved_email", await draft(client))
        assert result.data == "Demo approved. No SMTP connection was made."


def test_live_mode_requires_complete_configuration(monkeypatch):
    monkeypatch.delenv("SMTP_PASSWORD")
    with pytest.raises(SystemExit, match="SMTP_PASSWORD"):
        live_server()
