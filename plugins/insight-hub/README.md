# Insight Hub plugin for Claude Code

Connects Claude Code to an Insight Hub server over MCP (Streamable HTTP) and adds slash commands, skills and persona subagents for asking the policy documents and the operational database.

## What is inside

```
plugins/
├── .claude-plugin/marketplace.json     local marketplace "insight-hub-local"
└── insight-hub/
    ├── .claude-plugin/plugin.json      manifest (name insight-hub, v0.1.0)
    ├── .mcp.json                       MCP server "insight-hub" (HTTP + bearer token)
    ├── commands/                       /insight-hub:ask, :tables, :policy, :sql
    ├── skills/                         sql-analyst, docs-research, docs-plus-data
    └── agents/                         data-analyst, policy-advisor, support-agent, generalist
```

## 1. Set the environment variables

The MCP config reads two variables from the environment that starts `claude`:

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `INSIGHT_HUB_URL` | no | `http://127.0.0.1:8011/mcp` | The Insight Hub MCP endpoint (the server mounts it at `/mcp`) |
| `INSIGHT_HUB_TOKEN` | yes | none | Your personal Insight Hub access token, sent as `Authorization: Bearer <token>` |

### Get a token (My access page)

1. Sign in to the Insight Hub portal (for a Render deployment: `https://<service>.onrender.com/`).
2. Open **My access** -> **Access tokens for Claude Code / MCP**, enter a name and an expiry, click **Create token**.
3. Copy the token (`ih_...`) right away: it is shown **once** (the server stores only its SHA-256). The page also shows
   the exact commands below with your URL and token filled in.

The token runs as **you**: every MCP call gets your roles, tool permissions and data filters, exactly like the chat.
List and revoke your tokens on the same page; admins can see and revoke all tokens under Admin -> **MCP tokens**.
A missing, invalid, revoked or expired token gets HTTP 401; more than 60 calls a minute per token gets 429.

### Set the variables

Render deployment, PowerShell (current session):

```powershell
$env:INSIGHT_HUB_URL = "https://<service>.onrender.com/mcp"
$env:INSIGHT_HUB_TOKEN = "ih_..."
```

bash / zsh:

```bash
export INSIGHT_HUB_URL="https://<service>.onrender.com/mcp"
export INSIGHT_HUB_TOKEN="ih_..."
```

Local server: `INSIGHT_HUB_URL=http://127.0.0.1:8011/mcp` (the default when unset). Use `https://` for any server that
is not on your own machine. Never commit the token; it belongs in your shell profile or a secret manager, not in this
folder. See `DEPLOY_RENDER.md` at the repository root for the deployment itself.

## 2. Install

Quick test without installing (loads the plugin for one session only):

```bash
claude --plugin-dir plugins/insight-hub
```

Install from the local marketplace (run from the repository root):

```bash
claude plugin marketplace add ./plugins
claude plugin install insight-hub@insight-hub-local
```

Then start `claude`, run `/mcp` and check that `plugin:insight-hub:insight-hub` is connected. After editing plugin files, run `/reload-plugins` in a running session.

Validate the files at any time:

```bash
claude plugin validate plugins/insight-hub
claude plugin validate plugins
```

## 3. What you get

### MCP tools

Server `plugin:insight-hub:insight-hub`. Tools are named `mcp__plugin_insight-hub_insight-hub__<tool>` (use that form in permission rules):
`search_docs`, `list_documents`, `get_document_page`, `list_tables`, `describe_table`, `run_sql`, `find_relevant_tables`,
`semantic_catalog` (the semantic-layer catalog you may see) and `table_yaml` (one table's semantic YAML, filtered to your access).

### Slash commands

| Command | What it does |
| --- | --- |
| `/insight-hub:ask <question>` | Finds the relevant tables first, then answers with SQL and/or the documents, citing tables and `[Title, p.N]` |
| `/insight-hub:tables [question]` | No argument: lists the tables you can access. With a question: finds the relevant tables and describes their columns and joins |
| `/insight-hub:policy <question>` | Searches the policy documents and answers with page citations |
| `/insight-hub:sql <question>` | Turns a natural-language question into one read-only SELECT (`describe_table` then `run_sql`) and shows the SQL and the result |

Each command's `allowed-tools` is limited to this plugin's MCP tools.

### Skills (Claude loads them automatically when they match)

- `sql-analyst`: schema first, one read-only SELECT, revenue and late-delivery formulas, state filters.
- `docs-research`: focused `search_docs`, open pages for partial passages, follow cross-references, cite `[Title, p.N]`.
- `docs-plus-data`: rule first, facts second, encode the rule's thresholds in SQL, answer in three parts.

### Subagents (persona prompts)

| Agent | Tools | Use for |
| --- | --- | --- |
| `insight-hub:data-analyst` | database tools only | Numbers, counts, rankings, trends |
| `insight-hub:policy-advisor` | document tools only | Exact policy rules, exceptions, citations |
| `insight-hub:support-agent` | documents + database | Resolving a customer case, with a suggested reply |
| `insight-hub:generalist` | documents + database | Anything; picks the sources itself |

Invoke explicitly with `@agent-insight-hub:support-agent ...`, or let Claude delegate.

## Security

Every MCP call runs as the user who owns `INSIGHT_HUB_TOKEN`. The Insight Hub server applies that user's role, tool permissions and data-level access (allowed tables, row filters, hidden columns and masks) to each call, so you only ever get data you are allowed to see. The plugin's tool lists and personas are conveniences, not a security boundary: the server is. Treat the token like a password, and revoke it on the My access page if it leaks.
