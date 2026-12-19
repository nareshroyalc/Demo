# Brightline RAG Agent (demo)

A RAG agent over **5 policy PDFs** and **1 SQLite database**, with two doors:

| Endpoint | What it does |
|---|---|
| `POST /agent` | Full agent: routes between docs and DB, retrieves, **Gemini writes the answer** with citations |
| `/mcp` | **Retrieval only** (no LLM). Other agents (Claude Code, Claude Desktop, ...) plug in and reason themselves |

Both use the same retrieval layer ([app/retrieval.py](app/retrieval.py)). Vectors live in **Qdrant local mode** (`data/qdrant/`, no server).

## Two agent engines (same retrieval, same skills, same API)

`/agent` runs on **LangGraph** by default ([app/agent_graph.py](app/agent_graph.py)): an explicit graph with an `agent` node (Gemini + tools), a `tools` node and a loop between them ([diagram](docs/agent_graph.mmd)), plus checkpointer memory when the request includes a `thread_id`.
Set `AGENT_ENGINE=plain` to use the original hand-written loop ([app/agent.py](app/agent.py)); the app also falls back to it automatically if LangGraph cannot load.
Compare both on the same questions: `python scripts/compare_engines.py`.
Note: the Gemini free tier allows about 15 requests/min, and one question uses 2-6 requests.

## Personas

A persona is a role: extra instructions + the tools it may use + the skills it follows, defined in [personas/](personas/) as markdown files
(`generalist` default, `support-agent`, `data-analyst`, `policy-advisor`). Pick one in the chat box, or send `"persona": "<id>"` to `/agent`
(list them at `/api/personas`).

Tool scope is enforced by the server, as in SmartHub: tools outside a persona's list are never offered to the model and are refused if called.
The default persona produces exactly the original prompt, so existing behaviour is unchanged. Retrieval and `/mcp` do not use personas.
Test: `python scripts/test_personas.py` (structure) and `--live` (asks the model; about 10 requests).

## Streaming

`POST /agent/stream` runs the same agent as `/agent` but sends **server-sent events** while it works: `start`, `step` (a tool is called), `result` (the tool finished),
`token` (answer words) and `done` (the full result, same shape as `/agent`). The chat page uses it, so tool calls appear live and the answer types out.
It makes the same model calls as `/agent`, so it costs nothing extra. The LangGraph engine streams the words; the plain engine streams the steps and sends the final
text in one piece. `/agent` is unchanged. Try it: `python scripts/test_stream.py "your question" [persona]` (server on port 8010).

## Prompt cache (TTL)

The prompt that is identical on every request (system prompt + persona + skills + tool definitions) can be stored in a Gemini **explicit cache with a TTL**
([app/prompt_cache.py](app/prompt_cache.py)), one cache per persona, refreshed before it expires and rebuilt when a skill or persona file changes.
`PROMPT_CACHE=auto` (default) tries it; `PROMPT_CACHE=off` disables it; `PROMPT_CACHE_TTL_SECONDS` sets the TTL (default 3600).

It is an optimisation, never a dependency: if the API refuses (the free-tier key we tested returns 404 for the caches endpoint, or the prompt is below the
model's minimum size), the agent sends the full prompt as before and does not retry for 30 minutes. `/health` shows the cache status and `/agent` returns
`usage` (prompt tokens, cached tokens, whether the cache was used). Gemini's automatic (implicit) caching still applies once a prefix is large enough.
Tests: `python scripts/test_prompt_cache.py` (logic and request shapes, no key needed) and `--live`.

## Run

Needs Python 3.13, Node 20+ and pnpm. All commands start from the project root (`MCP\`), not from `web\`.

### 1. One-time setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe scripts\generate_demo_data.py   # 5 PDFs + data\demo.db (already generated)
cd web; pnpm install; cd ..
```

Then fill in `.env`:

| Variable | Why |
|---|---|
| `GEMINI_API_KEY` | The agent's LLM and embeddings |
| `JWT_SECRET` | Signs login tokens. Any long random text; without it, logins end when the server restarts |
| `DEMO_USER_PASSWORD` | Password for the seeded demo accounts (one per role, at least 10 characters) |

### 2a. Development: backend and UI in two terminals (live reload)

```powershell
# Terminal 1: backend API
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010 --reload

# Terminal 2: React UI (Vite dev server, proxies /api, /agent, /health to port 8010)
cd web; pnpm dev
```

Open http://localhost:3010. To use another port, set `WEB_PORT` (for example `$env:WEB_PORT="4000"`) before `pnpm dev`.

### 2b. Single server: build the UI once and FastAPI serves it

```powershell
cd web; pnpm build; cd ..
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010
```

Open http://127.0.0.1:8010. FastAPI serves `web/dist` at `/`. If there is no build, it serves the old `ui/` page.

### Notes
- Port 8010 is used because 8000 is often taken by another local app. To use a different backend port in dev mode, set `BACKEND_URL` (for example `$env:BACKEND_URL="http://127.0.0.1:8000"`) before `pnpm dev`.
- `ModuleNotFoundError: No module named 'app'` means uvicorn was started from inside `web\`. Run it from the project root.
- First start: if the vector index is missing, the server builds it automatically (embeds the 5 PDFs with Gemini into Qdrant). An admin can rebuild it with `POST /api/ingest`. Then log in and ask questions in **Chat**.
- Without a Gemini key, `/mcp` and keyword search still work; `/agent` explains that a key is needed.

## Use from Claude Code

```powershell
claude mcp add --transport http brightline http://127.0.0.1:8000/mcp
# or load the whole plugin (MCP config + skills):
claude --plugin-dir .
```

Tools: `search_docs`, `list_documents`, `get_document_page`, `list_tables`, `describe_table`, `run_sql` (read-only).
Skills: `docs-research`, `sql-analyst`, `docs-plus-data` in [skills/](skills/).
Optional locally, required when hosted: `MCP_TOKEN` (Bearer token for `/mcp`) and `APP_PASSWORD` (UI and `/agent`).

## Deploy on Render (free)

1. Push this repo to GitHub, then in Render: **New > Blueprint**, pick the repo ([render.yaml](render.yaml) does the rest).
2. When asked, paste your `GEMINI_API_KEY` (never commit it). Render generates `MCP_TOKEN` and `APP_PASSWORD`; read them under the service's **Environment** tab.
3. Open `https://<name>.onrender.com`: the browser asks for a password (any username, password = `APP_PASSWORD`).
4. Connect Claude Code:
   ```
   claude mcp add --transport http brightline https://<name>.onrender.com/mcp --header "Authorization: Bearer <MCP_TOKEN>"
   ```

Free-tier behaviour: the service sleeps after 15 min idle (first request takes ~30-60 s), and the disk is wiped on restart,
so the app re-embeds the 5 PDFs automatically at startup (a few seconds, needs `GEMINI_API_KEY`).
`/agent` is rate-limited per IP (`AGENT_RATE_PER_MIN`, default 8) to protect the Gemini quota.

### Connect from the claude.ai website / Claude Desktop (custom connector)

The connector form cannot send custom headers, so `/mcp` also accepts the token in the URL:
`https://<name>.onrender.com/mcp?token=<MCP_TOKEN>`. Treat that URL as a secret (the app redacts it from its own logs).

## Try these questions

- Docs only: "What is the refund window for damaged items?"
- Data only: "Top 5 customers by revenue, excluding cancelled orders."
- Both: "Which delivered orders were late, and what compensation does policy give per lateness band?"

## Layout

```
app/        retrieval.py (shared) · mcp_server.py (/mcp) · agent.py (/agent) · ingest.py · main.py
skills/     SKILL.md playbooks (used by the agent AND by Claude Code)
ui/         React app (no build step), served at /
scripts/    generate_demo_data.py · test_mcp_client.py · smoke_retrieval.py
data/       docs/*.pdf · demo.db · qdrant/ (created on indexing)
```

## Safety notes

- `run_sql` opens SQLite read-only, allows a single SELECT/WITH, rejects write keywords, caps rows (200) and time (5 s).
- Retrieved PDF text is untrusted data; skills tell the model to ground answers in tool results.
- PDF text is sent to the Gemini API for embeddings and answers: do not use confidential documents on a free tier.



python scripts\show_data.py tables
python scripts\show_data.py tables customers
python scripts\show_data.py 3
python scripts\show_data.py all


## Semantic layer (relevant tables for a question)

`app/semantic_layer.py` gives the agent only the tables a question needs, instead of every table.

```
python scripts/build_semantic_layer.py               # introspect -> YAML -> catalog.json -> vectors/Qdrant -> Neo4j
python scripts/build_semantic_layer.py --refresh     # regenerate descriptions with ONE Gemini call (overwrites YAML edits)
python scripts/build_semantic_layer.py --no-neo4j --ask "which deliveries missed SLA"
```

- **Source of truth:** `data/semantic/tables/<table>.yaml` (description, concept, synonyms, column descriptions, `pii`) and
  `data/semantic/ontology.yaml` (concepts, named relationships such as Customer PLACED_ORDER Order). They are generated
  by the LLM (heuristics without a key) only when missing or with `--refresh`; your edits are kept. `catalog.json` and
  `vectors.json` are caches.
- **Retrieval:** one doc per table, embedded (Qdrant collection `schema_tables`, `vectors.json` fallback), scored together with
  BM25 + synonym phrases; the top 3 tables are joined via the shortest FK path (Neo4j `BL*` nodes, in-memory fallback).
  You get back each table with a score, a reason, the relevant columns and the join keys.
- **Agent:** the `find_relevant_tables(question)` tool (and `list_tables(question=...)`). The system prompt tells the agent to call it before writing SQL.
- **RBAC:** results go through `app/guard.py`. Hidden tables and columns never appear. Row-scoped or masked users get no sample values.
- **API:** `GET /api/semantic/tables?q=`, `GET /api/semantic/catalog`, `GET /api/semantic/graph`, `GET /api/semantic/tables/{t}/yaml`
  (all authenticated and filtered by RBAC). Admin only: `PUT /api/semantic/tables/{t}/yaml` (`{"yaml": "..."}`, validated against demo.db) and
  `POST /api/semantic/rebuild?refresh=false&neo4j=true`.
- **Neo4j** (`NEO4J_*` in `.env`): only `BLTable/BLColumn/BLConcept` nodes are written or deleted. Set `SEMANTIC_GRAPH=memory` to skip it.

## Auth, data-driven RBAC and MLflow (backend)
- **Auth:** `/api/auth/register|login|refresh|logout|me` (bcrypt + JWT, rotating refresh tokens). `/agent`, `/agent/stream`, `/api/search`, `/api/tables*`, PDF files and `/api/admin/*` need `Authorization: Bearer <access_token>`. New users get `viewer`. Set `JWT_SECRET`; set `DEMO_USER_PASSWORD` to seed one demo account per role (`admin@`, `support.east@`, `analyst@`, `advisor@`, `manager.west@`, `viewer@brightline.demo`). Users/policies live in `data/app.db` (not `demo.db`).
- **Roles:** `admin`, `support_agent` (own region), `data_analyst` (names/ticket notes masked), `policy_advisor` (all docs, no data), `regional_manager` (own region, all docs), `viewer` (public docs + products). Roles grant personas (`role_personas`); persona tool scope still applies.
- **Policies are rows** (admin CRUD at `/api/admin/policies/{role-personas|tables|rows|masks|docs|doc-access}`, users at `/api/admin/users/{id}/roles|attributes`, audit at `/api/admin/audit`). Row policies support `$user.region` and via-keys (e.g. `support_tickets.customer_id` via `customers`). Every write bumps `data_access_version`, so changes apply without a restart.
- **Enforcement (`app/guard.py`):** every tool (agent engines and `/mcp`) goes through one wrapper. `run_sql` is parsed with sqlglot: one SELECT only, and every protected table is replaced by a filtered, masked subquery (joins, CTEs, UNIONs can't get around it); it runs on a read-only connection with a row cap and timeout. Documents are filtered by classification. `DATA_SCOPE_MODE=off|shadow|on` (default on). If the policy DB fails, everything is denied. Allow/deny/mask decisions are audited.
- **/mcp** still uses `MCP_TOKEN` and acts as `MCP_SERVICE_ROLE` (default `admin`, the old behaviour; set a narrower role).
- **MLflow (optional):** one trace per question tagged with a pseudonymous user, role, persona and thread, with tool and RBAC spans plus token usage. Store: `mlruns/mlflow.db`. UI: `pip install mlflow==3.18.2 && mlflow ui --backend-store-uri sqlite:///mlruns/mlflow.db`. Turn it off with `MLFLOW_ENABLED=false`.
- **Tests:** `python -m pytest tests -q` (no LLM).
