# Gatent

**The web action layer for agents.** Declarative watch/extract/diff/notify modules exposed over REST, MCP, and CLI.

Status: **v0.1.0** (alpha, open-core, Apache-2.0)

## What it does

Gatent turns "watch this page/API and tell me when something changes" into a YAML file. Each module declares:

- **navigate** - where to go (HTTP API call or browser via Playwright)
- **extract** - what to pull out (CSS selectors or JSONPath)
- **transform** - cleanup (regex, coalesce, cast)
- **diff** - what counts as a change (identity fields, content fields)
- **route** - where changes go (sinks + notifiers, with severity and approval gates)

Every module is available as:
- an **MCP tool** any agent can call (`gatent serve --mcp-stdio`)
- a **REST endpoint** (`POST /v1/modules/{id}/run`)
- a **CLI command** (`gatent run my-watcher`)

Schedules can be written in a module (`triggers:`) but nothing runs them yet. Use cron or Task Scheduler to call `gatent run` for now.

## Quickstart

```bash
git clone https://github.com/gatent/gatent && cd gatent
pip install -e .

# Scaffold a module from a template
gatent modules init my-watcher --template hn-watcher

# Run it once
gatent run my-watcher

# Serve REST + Swagger UI
gatent serve
# -> http://127.0.0.1:8200/v1/docs

# Expose all modules as MCP tools (Claude Desktop, Cursor)
gatent serve --mcp-stdio
```

Claude Desktop config:

```json
{
  "mcpServers": {
    "gatent": { "command": "gatent", "args": ["serve", "--mcp-stdio"] }
  }
}
```

## Profiles

- **solo_local** (default): SQLite state, YAML module files, OS keychain vault. Zero cloud dependencies.
- **cloud**: Supabase state store, Notion config store, envelope-encrypted vault (AWS KMS + Postgres), Playwright browser runner. Install with `pip install -e ".[cloud]"`. Deployable to Modal via `gatent/deploy.py`.

## Approvals

A module that changes something (submits a form, or sends a non-GET request) can be gated with `requires_approval: true` on a route, or at the top level of the module. A gated run stops before its first request:

```bash
gatent run my-booking --payload '{"site": "A14"}'   # pauses and prints an approval id
gatent approvals list
gatent approvals approve <id>   # shows what will happen, then asks
gatent approvals deny <id>
```

- Each request works once, expires after 24 hours, and is void if the module file changes.
- Gating is opt-in. A module without `requires_approval` runs straight away.
- For a gated module that only reads, the results are fetched, and the gated ones are held back from sinks and notifiers until you approve.
- Approving is only possible from the command line, not over REST or MCP. An agent that can run shell commands as you can still run the approve command, so don't give one that access if you rely on this gate.
- If the gated route has notifiers, they are told that a request is waiting. Approving from the notification itself is not built yet.
- The `cloud` profile can pause a run but cannot approve one yet, so gated actions stay blocked there.

## Example modules

`modules/` holds example YAML. These show the format and have **not** been tested against the live sites, whose pages, APIs and terms of use you should check first:

| Module | Use case | Auth |
|---|---|---|
| `procore-rfi-watcher` | Construction RFI monitoring | api_key |
| `rec-gov-availability` | Campsite availability alerts | none |
| `rec-gov-book` | Campsite booking (approval-gated) | session_login |
| `kdp-title-status` | Amazon KDP publishing status | session_login |
| `ntfy-approval-gate` | Early sketch of push approvals; needs a callback server that does not exist yet | none |

Modules with `mcp_exposed: false` are hidden from MCP clients, which can neither list nor call them.

## Security model

- Credentials never live in module YAML - only `auth_profile_id` references.
- solo_local: secrets in the OS keychain.
- cloud: envelope encryption (AES-256-GCM, per-secret DEKs, KMS-wrapped), AAD-bound to profile IDs, with an audit log. Not yet tested end to end.

## License

Apache-2.0. Copyright Empty-M Software LLC.
