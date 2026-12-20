# MCP server

Cognition MeetingOS exposes its agent tools over the [Model Context Protocol](https://modelcontextprotocol.io), so a manager can ask Claude Desktop, Claude Code or Cursor things like "what's overdue on my team?" or "what does BMS mean here?" and get answers from the company's own data.

- Endpoint: `https://<your-backend>/mcp` (streamable HTTP, stateless). Locally: `http://localhost:8010/mcp`.
- Server name: `cognition-agent`. Code: `backend/mcp_server.py`, tests: `backend/tests/test_mcp.py`.

## Tools

| Tool | What it does |
|---|---|
| `lookup_company_knowledge(terms)` | Meaning of company terms (acronyms, projects, clients) plus lessons learned from past corrections. 1 to 10 terms. |
| `search_past_decisions(query, limit=5)` | Decisions and risks from past meetings the caller may see. |
| `search_open_tasks(queries, owner_name?)` | Open tasks that match titles or topics, optionally only one member's (by name). |
| `get_member_workload(names)` | Open and overdue task counts per named member (overdue as in the web app). A person outside your scope (a manager sees themselves and their team, an owner everyone) comes back as `{name, visible: false, note}` instead of a zero. |
| `list_overdue_tasks()` | Tasks past their deadline and not done, most overdue first (max 50). |
| `propose_task(title, description, owner_name, deadline_text, meeting_id?)` | Creates a **pending** task (`source: "mcp"`, `needs_review: true`, "Proposed via MCP; needs manager approval"). It never creates an approved task: a manager approves it in the web app. Managers and owners only. |

No tool takes a company id. The company always comes from the token.

### Who sees what

The token resolves to a user, and the same access rules as the web app apply (`backend/access.py`):

- Owner (`pm`): the whole company.
- Manager: their own team's tasks and meetings.
- Employee: only their own tasks and the meetings they were part of. An employee token can read, but `propose_task` returns a tool error, and `get_member_workload` only answers for the employee themselves.

Errors come back as MCP tool errors (`isError: true`) with a short message; secrets are scrubbed from them.

## Getting a token

It is the same per-user token the Chrome extension uses (`mos_ext_...`).

1. Sign in to the web app as an owner or manager.
2. Open the **Connect extension** page and click Connect. The token is shown once. Copy it.
3. Keep it secret. It acts as you.

Notes: a user has one token. Connecting again (for the extension or for MCP) replaces the old one, so the other client must be updated. Disconnect on the same page revokes it. If a user leaves the company the token stops working. Only the SHA-256 hash is stored.

Every request needs `Authorization: Bearer mos_ext_...`; without it the server answers 401 before MCP sees the request. The scheme name is case-insensitive (`bearer` works).

## Connect a client

Replace the URL and token below.

### Claude Code

```bash
claude mcp add --transport http cognition-agent https://YOUR-BACKEND/mcp \
  --header "Authorization: Bearer mos_ext_XXXXXXXX"
```

or in `.mcp.json`:

```json
{
  "mcpServers": {
    "cognition-agent": {
      "type": "http",
      "url": "https://YOUR-BACKEND/mcp",
      "headers": { "Authorization": "Bearer mos_ext_XXXXXXXX" }
    }
  }
}
```

### Claude Desktop

Claude Desktop's built-in connector UI (Settings, Connectors) needs OAuth and is not supported by this server; use the `mcp-remote` snippet below (unverified).

Desktop's config file launches local commands, so bridge the remote server with `mcp-remote` (needs Node). Edit `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "cognition-agent": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://YOUR-BACKEND/mcp", "--header", "Authorization:${COGNITION_AUTH}"],
      "env": { "COGNITION_AUTH": "Bearer mos_ext_XXXXXXXX" }
    }
  }
}
```

(The token sits in `env` because a space inside an argument is mishandled on some platforms.) Restart Claude Desktop.

### Cursor

`~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "cognition-agent": {
      "url": "https://YOUR-BACKEND/mcp",
      "headers": { "Authorization": "Bearer mos_ext_XXXXXXXX" }
    }
  }
}
```

## Try it with the MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

In the page: transport **Streamable HTTP**, URL `http://localhost:8010/mcp`, add the header `Authorization: Bearer mos_ext_...`, Connect, then List Tools and call `list_overdue_tasks`.

Quick check without any client: a request with no token must return 401.

```bash
curl -i -X POST http://localhost:8010/mcp -H 'Content-Type: application/json' -d '{}'
```
