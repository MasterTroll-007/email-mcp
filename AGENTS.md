# Email MCP

Keep the public tool surface limited to drafting and submitting a draft for review.
The client collects approval. Never add a tool argument that can grant it.

- Keep demo mode offline. Use synthetic addresses and a mock SMTP connection in tests.
- Preserve the exact reviewed recipient, subject and body. A replacement invalidates pending approval.
- Consume each draft before network I/O. Never automatically retry an ambiguous SMTP result.
- Keep live credentials and message bodies out of logs, fixtures and error responses.
- For changes to approval, exercise both MCP protocol modes and add a failing regression test first.

Run `uv run --locked pytest -q`, `uv run --locked ruff check .` and
`uv run --locked ruff format --check .`. Update the README when tool inputs or setup change.
