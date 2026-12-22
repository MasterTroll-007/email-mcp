"""Review a sample email over a real MCP stdio connection. Never enables SMTP."""

import asyncio
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StdioTransport


async def review(message, response_type, params, context):
    print(message)
    try:
        answer = await asyncio.to_thread(input, "> ")
    except EOFError:
        return ElicitResult(action="cancel")
    if answer != "SEND":
        return ElicitResult(action="decline")
    return ElicitResult(action="accept", content={"value": answer})


async def main():
    transport = StdioTransport(sys.executable, [str(Path(__file__).with_name("server.py"))])
    async with Client(transport, elicitation_handler=review) as client:
        draft = await client.call_tool(
            "create_draft",
            {
                "to": "reviewer@example.com",
                "subject": "Booking service update",
                "body": "Hi Alex,\n\nThe booking tests passed. Can you review the release notes?",
            },
        )
        result = await client.call_tool("send_approved_email", {"draft_id": draft.data["draft_id"]})
        print(result.data)


if __name__ == "__main__":
    asyncio.run(main())
