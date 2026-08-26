# AgentMesh Architecture

AgentMesh is a coordination platform for AI coding agents. Multiple coding
sessions (Claude Code, Kiro CLI, Codex CLI, Cursor, Gemini CLI, OpenHands, …)
connect to a single coordinator and collaborate on the same repository like a
real engineering team: shared state, file locks, live events, dependency
tracking, and shared project memory.

## Design principle: the coordinator lives outside the project

Like Docker Desktop or the Git daemon, AgentMesh runs as an independent
service. A user's repository contains only a lightweight marker:

```
my-project/
└── .agent/
    └── config.yaml     # project id + coordinator URL, nothing else
```

Everything stateful — databases, queues, logs — lives in the coordinator's own
containers. Deleting `.agent/` fully disconnects a project.

## System overview

```mermaid
flowchart LR
    subgraph sessions["AI Coding Sessions"]
        A1["Claude Code<br/>(backend)"]
        A2["Claude Code<br/>(frontend)"]
        A3["Kiro CLI<br/>(docs)"]
    end

    subgraph coordinator["AgentMesh Coordinator (FastAPI)"]
        MCP["MCP Server"]
        REST["REST API /api/v1"]
        WS["WebSocket Gateway"]
        REG["Agent Registry"]
        LM["Lock Manager"]
        SCH["Task Scheduler"]
        DEP["Dependency Manager"]
        EB["Event Bus"]
        MEM["Semantic Memory"]
    end

    DASH["React Dashboard"]

    A1 & A2 & A3 -- "MCP tools" --> MCP
    DASH -- "REST + WS" --> REST & WS
    MCP --> REG & LM & SCH & MEM
    REG & LM & SCH & DEP --> EB
    EB --> WS

    EB <--> RD[("Redis<br/>pub/sub, presence, leases")]
    REG & SCH & DEP & MEM <--> PG[("PostgreSQL<br/>system of record")]
```

## Services (target decomposition)

| Service | Responsibility | Milestone |
|---|---|---|
| Coordinator Service | FastAPI app hosting everything below | 1 |
| Agent Registry | Registration, sessions, heartbeats, presence | 2 |
| Lock Manager | Exclusive/shared file locks, leases, wait queues, deadlock prevention | 3 |
| Event Bus | Redis pub/sub, typed event catalog | 4 |
| WebSocket Gateway | Live event streaming to agents and dashboard | 4 |
| World State + Dashboard API | Aggregated project snapshot over REST | 5 |
| Dashboard | React UI: agents, tasks, locks, timeline | 6 |
| MCP Server | Coordination tools for every coding assistant | 7 |
| Task Scheduler | Assignment, priorities, blocked-work detection | 8 |
| Dependency Manager | Task dependency graph, readiness propagation | 8 |
| Semantic Memory | Decisions, contracts, conventions, known issues | 9 |
| Plugin adapters | Per-tool integration glue | 10 |

All services are modules inside one FastAPI process in v1 — modular monolith.
Clean internal boundaries (each service owns its tables and exposes a Python
interface) keep later extraction into separate processes cheap.

## Layering (clean architecture)

```
api/        HTTP/WS transport: routers, request/response schemas
services/   business logic; depends on repositories, never on transport
db/         SQLAlchemy models + repositories (added from Milestone 2)
core/       cross-cutting infrastructure: config, db engine, redis, logging
```

Rules:

- `api` may import `services` and `core`; never the reverse.
- `services` are transport-agnostic — the same service backs REST, WS, and MCP.
- Stateful resources (engine, Redis client) are created once in the lifespan
  and injected via FastAPI dependencies — no module-level singletons, so tests
  swap fakes trivially.

## Storage split

**PostgreSQL** is the system of record: projects, agents, tasks, locks
(durable state), events (history), knowledge. Alembic manages the schema; the
declarative base carries a naming convention so migrations are reversible.
Knowledge storage is designed so pgvector can be added later without a rewrite.

**Redis** holds hot, ephemeral state: pub/sub event fan-out, heartbeat/presence
keys with TTL, lock leases. Crash recovery falls out of TTL expiry — a dead
agent's presence and leases evaporate; Postgres keeps the durable record.

## Startup and health model

The coordinator starts even when Postgres/Redis are down and reports truth via
two probes:

- `GET /healthz` — liveness: the process is up. No dependency checks.
- `GET /readyz` — readiness: pings Postgres and Redis concurrently (3 s
  bound); returns `503` with per-component status while anything is down.

This makes compose start ordering irrelevant and lets the coordinator ride out
dependency restarts (`pool_pre_ping` re-establishes DB connections).

## Configuration

`pydantic-settings` with the `AGENTMESH_` prefix and `__` nesting
(`AGENTMESH_DATABASE__HOST`). Secrets are `SecretStr` — never in logs or
`repr`. A `.env` file is honoured in development; containers get plain env
vars. No config files inside user projects beyond `.agent/config.yaml`.

## Agent registry and presence (Milestone 2)

### Data model

```mermaid
erDiagram
    projects ||--o{ agents : has
    agents ||--o{ sessions : "connects via"

    projects {
        string id PK "slug from .agent/config.yaml"
        string name
        timestamptz created_at
    }
    agents {
        uuid id PK
        string project_id FK
        string name
        string tool "claude-code, kiro-cli, ..."
        jsonb capabilities
        string status "last self-reported"
        text current_task
        timestamptz registered_at
        timestamptz last_seen_at
    }
    sessions {
        uuid id PK
        uuid agent_id FK
        timestamptz started_at
        timestamptz ended_at "null while open"
        string end_reason "disconnect | expired"
    }
```

### Presence: Postgres records, Redis decides liveness

Heartbeats are **not** stored as rows (a `heartbeats` table at 10 s intervals
is pure write amplification). Instead:

- Each heartbeat refreshes a Redis key `agentmesh:presence:{agent_id}`
  (payload: status, current task, ETA) with a TTL of 30 s — three missed
  beats — and updates `agents.last_seen_at` in Postgres.
- **Effective status** = stored status overlaid with liveness: if the Redis
  key is gone, the agent is `offline` no matter what Postgres says.
- A background **reaper** (10 s interval) reconciles: any non-offline agent
  whose key expired is marked offline and its open session is closed with
  reason `expired`. Crashed agents therefore clean themselves up with zero
  bookkeeping.
- A heartbeat arriving after the reaper won is a **revival**: status is
  restored and a fresh session opens. Reaper/heartbeat races are benign by
  construction.

```mermaid
sequenceDiagram
    participant A as Agent (adapter)
    participant C as Coordinator
    participant R as Redis
    participant P as Postgres

    A->>C: POST /agents/register
    C->>P: insert agent + session (project upserted)
    C->>R: SET presence:{id} EX 30
    C-->>A: identity + heartbeat contract (10 s / TTL 30 s)

    loop every 10 s
        A->>C: POST /agents/{id}/heartbeat {status, task, eta}
        C->>P: update status, last_seen_at
        C->>R: SET presence:{id} EX 30 (refresh)
    end

    Note over A: agent crashes — no goodbye
    Note over R: key expires after 30 s
    C->>R: reaper sweep: key gone?
    C->>P: status=offline, close session (expired)
```

### Registration contract

`POST /api/v1/agents/register` returns the heartbeat contract
(`heartbeat_interval_seconds`, `presence_ttl_seconds`) so adapters never
hardcode timing. Registering auto-creates the project (idempotent upsert —
concurrent registrations are safe). `offline` cannot be self-reported; it is
only assigned by disconnect or the reaper, which keeps the state machine
one-directional and race-free.

## Lock manager (Milestone 3)

Files are the unit of coordination: an agent locks the paths it is editing,
others wait or work elsewhere. Postgres is the lock authority — grants and
FIFO wait queues need transactional atomicity and dashboard queryability that
TTL keys cannot provide.

### Semantics

- **Modes**: many active `shared` grants OR one `exclusive` grant per path.
- **Strict FIFO**: nobody barges past queued waiters, even when compatible
  with the current holders — prevents writer starvation.
- **Leases**: every grant carries `expires_at`. Conflict checks ignore expired
  grants (and lazily release them); the LockSweeper (10 s) expires overdue
  grants on idle paths and promotes their queues. A holder renews via
  `POST /locks/{id}/renew`.
- **Reentrancy**: re-acquiring a held path renews the lease and returns the
  same grant. A *sole* shared holder may upgrade to exclusive in place; with
  co-holders the upgrade is refused (classic upgrade deadlock avoided).
- **Paths are canonicalized** (`.\backend\auth.py` → `backend/auth.py`);
  absolute paths and `..` are rejected.

### Concurrency model

All lock mutations for a project run under a PostgreSQL advisory transaction
lock (`pg_advisory_xact_lock` on the project key). That serializes
acquire/release/promote per project, so every decision — including deadlock
detection — sees a consistent snapshot. Lock operations are millisecond-scale
row work, so per-project serialization is not a bottleneck at v1 scale.

### Deadlock prevention

At enqueue time the coordinator builds the wait-for graph (waiting agent →
agents holding what it waits for) and rejects any wait that would close a
cycle (HTTP 409). The rejected agent releases its locks and retries — cheap,
and cycles never form. Lease expiry is the backstop for anything unforeseen.

### Crash recovery

Graceful disconnect and the presence reaper both call
`release_all_for_agent`: every grant is released (`disconnected`), every
queued wait is cancelled, affected queues are promoted. A crashed agent
therefore frees its files within one presence TTL (~30 s) worst case, or one
lease if the coordinator itself lost the presence record.

```mermaid
sequenceDiagram
    participant A as Agent A
    participant B as Agent B
    participant C as Coordinator

    A->>C: acquire backend/auth.py (exclusive)
    C-->>A: 201 granted (lease 300 s)
    B->>C: acquire backend/auth.py (exclusive)
    C-->>B: 202 queued (position 1)
    B->>C: GET /locks/waiters/{id}?timeout_seconds=30 (long-poll)
    A->>C: release
    C->>C: promote queue head -> grant B
    C-->>B: granted (lock id, lease)
```

## Event bus and WebSocket gateway (Milestone 4)

Everything the coordinator does emits a typed event. Events are dual-written:

- **PostgreSQL `events` table** — durable timeline, paginated via
  `GET /projects/{id}/events?limit=&before=&types=`. Source of truth.
- **Redis pub/sub** (`agentmesh:events:{project}`) — live fan-out to every
  WebSocket subscriber and (later) MCP long-polls.

### Outbox-lite: fan-out only after commit

`EventBus.publish` inserts the event row inside the caller's transaction and
stages the Redis message on the session. `flush_pending` fans out **after the
transaction commits** (request teardown, or explicitly in background tasks).
A rolled-back operation therefore never emits a live event — the WS stream
can never contradict REST state. Redis being down costs only liveness:
history is already durable, failures are logged, not raised.

Delivery contract: live events are at-most-once hints; missed events are
recovered from the timeline.

### Event catalog

| Lifecycle (coordinator-only) | Domain (agent-publishable via POST /events) |
|---|---|
| `agent.joined` / `agent.disconnected` / `agent.revived` | `task.started` / `task.finished` / `task.failed` |
| `file.locked` / `file.unlocked` / `file.lock_queued` | `api.changed` / `schema.changed` / `docs.updated` |
| | `tests.passed` / `tests.failed` / `security.issue` |

Agents publishing lifecycle types get 422; publishing into a project they do
not belong to gets 403. Payloads are capped at 32 KB.

### Live notification flow (the M6 dashboard / adapter loop)

```mermaid
sequenceDiagram
    participant BE as Backend agent
    participant C as Coordinator
    participant R as Redis
    participant FE as Frontend agent (WS)

    FE->>C: WS connect /api/v1/ws/projects/demo
    C-->>FE: {"type": "stream.connected"}
    BE->>C: POST /events {type: api.changed, payload: {endpoint: POST /login}}
    C->>C: insert events row (tx)
    C->>R: PUBLISH after commit
    R-->>C: fan-out
    C-->>FE: {"type": "api.changed", payload: ...}
    Note over FE: regenerates API client, no human prompting
```

The WebSocket gateway validates the project (closes 4004 if unknown), sends a
`stream.connected` hello, then forwards every project event as JSON — same
shape as REST events. Client frames are drained only to detect disconnects.

## World state (Milestone 5)

One aggregated read model, `GET /api/v1/projects/{id}/state`:

```jsonc
{
  "project": {...},
  "generated_at": "...",           // snapshot point
  "agents": [...],                 // with live presence overlay + ETA
  "presence": {"counts": {...}, "total": n},
  "locks": [...],                  // active grants
  "lock_waiters": [...],           // queued waits
  "recent_events": [...]           // newest-first, capped at 20
}
```

Tasks and dependencies join this shape in Milestone 8.

**Consumption pattern — snapshot + delta**: clients fetch the snapshot, then
apply live WebSocket events on top; on reconnect they refetch. No sequence
numbers needed — the snapshot is always cheap and authoritative.

`WorldStateService` composes the existing services (registry overlay, lock
view, event history) rather than re-querying, so aggregate and per-resource
endpoints can never disagree.

`GET /api/v1/projects` now returns per-project headline stats
(`agents_total`, `agents_alive`, `locks_active`) for the dashboard home.

## Dashboard (Milestone 6)

React 18 + TypeScript + Vite + Tailwind v4 + shadcn-style components +
TanStack Query, in `dashboard/`. Two views:

- **Projects home** — every project with live stats (agents alive/total,
  active locks).
- **Project console** — presence strip, agents grid (status, current task,
  ETA, capabilities, last-seen), locks + wait queues, event timeline.

**Live updates** follow the platform's snapshot + delta contract: the world
state query renders, the WebSocket subscription invalidates it on every
event (events are low-rate; refetching keeps one source of truth), and a
30 s polling fallback covers quiet disconnects. Reconnects use exponential
backoff and refetch on reopen, so nothing missed stays missing.

**Design language** — a control room, not a marketing site: deep blue-ink
dark theme (default) with an equally deliberate light theme; Archivo display
/ Inter body / JetBrains Mono for all data (paths, ids, timestamps); status
colors *are* the palette (teal = live, amber = busy, violet = waiting, coral
= contention, slate = offline). The signature element is **the wire** — a
thin strip under the header that pulses on every incoming event and carries
the last event inline. Motion respects `prefers-reduced-motion`.

**Serving**: dev = Vite on :8401 proxying `/api` (HTTP + WS) to :8400;
container = nginx serving the static build with the same proxy — the app is
origin-free either way. `docker compose up` brings up the full product.

`examples/demo_agents.py` generates realistic traffic (three agents
heartbeating, locking, publishing) to exercise the dashboard.

## MCP server (Milestone 7)

`agentmesh-mcp` is a thin per-session sidecar (stdio transport) that bridges
MCP tools to the coordinator's REST API. Each coding session runs its own
instance; the coordinator stays the only stateful service.

```mermaid
flowchart LR
    S["Coding session<br/>(Claude Code / Cursor / ...)"] -- "MCP stdio" --> M["agentmesh-mcp<br/>(sidecar)"]
    M -- "REST /api/v1" --> C["Coordinator"]
    M -. "auto-heartbeat<br/>(contract interval)" .-> C
```

**Configuration discovery**: env (`AGENTMESH_URL`, `AGENTMESH_PROJECT`) →
`.agent/config.yaml` found by walking up from cwd → defaults (local
coordinator, project named after the directory). Starting a session anywhere
inside a repo with an `.agent/` marker joins that repo's project.

**Session behaviors the model never has to think about:**

- *Auto-heartbeat*: after `register_agent`, the sidecar beats on the
  contract interval the coordinator issued, repeating the last reported
  status. Presence can only lapse if the process dies — exactly when it
  should.
- *Automatic context*: `register_agent` returns a compact world bundle —
  peers, held locks, ten recent events, presence — the spec's "no manual
  prompting" join experience.
- *Lock bookkeeping*: the sidecar tracks path → lock id, so `unlock_file`
  takes the path the model already knows, not a server id.
- *Graceful goodbye*: on stdio close the sidecar disconnects the agent so
  locks free immediately instead of via TTL.

**Tools** (13): `register_agent`, `heartbeat`, `start_task`,
`complete_task`, `fail_task`, `lock_file`, `wait_for_lock`, `unlock_file`,
`publish_event`, `broadcast`, `list_agents`, `get_world_state`,
`get_recent_changes`. `lock_file` waits up to `wait_seconds` for contended
paths and returns a `waiter_id` resume handle when still queued.
`query_memory` arrives with the Milestone 9 memory service.

Coordinator rejections surface as `{"error", "status_code"}` payloads rather
than protocol failures, so the model can read "would deadlock — release your
locks and retry" and act on it.

**Hooking up a coding assistant** (Claude Code example):

```bash
claude mcp add agentmesh -- uv --project /path/to/agentmesh/server run agentmesh-mcp
```

## Task scheduler and dependency graph (Milestone 8)

A shared work queue with dependencies, built on the same primitives as the
rest of the platform (advisory-lock serialization, event bus, TTL recovery).

### Model

```mermaid
erDiagram
    tasks ||--o{ task_dependencies : "blocks via"
    tasks {
        uuid id PK
        string project_id FK
        string title
        string status "todo | in_progress | done | failed | cancelled"
        int priority "higher wins; FIFO tiebreak"
        uuid assigned_to FK "null when unclaimed"
    }
    task_dependencies {
        uuid task_id PK
        uuid depends_on_id PK
    }
```

- **Blocked is derived, never stored**: a todo task with any dependency not
  done. `claim_next` only ever sees ready tasks.
- **Dependencies are declared at creation only**, so a new task can never be
  depended upon yet — cycles are structurally impossible, no detection
  needed.
- **Pull scheduling**: idle agents call `claim_next` (REST or the
  `claim_next_task` MCP tool) and receive the highest-priority ready task,
  FIFO within a priority. Claims run under a per-project advisory lock
  (separate key namespace from file locks), so a task can never be claimed
  twice — no duplicate work by construction.
- **Readiness propagation**: completing a task re-evaluates its dependents;
  each one that just became fully unblocked emits `task.ready` — the
  "backend finished, frontend can start" notification, delivered live over
  the event bus with no human prompting.
- **Failure semantics**: a failed task keeps its dependents blocked and can
  be re-claimed explicitly (retry). `claim-next` distinguishes "nothing to
  do" from "work exists but is blocked" (`blocked_tasks` count).
- **Crash recovery**: disconnect and the presence reaper release an agent's
  in-progress tasks back to todo (`task.released`), exactly like lock
  recovery.

New coordinator-only events: `task.created`, `task.ready`, `task.released`,
`task.cancelled`.

### Surfaces

REST: `POST /tasks`, `POST /tasks/claim-next`, `/tasks/{id}/claim | complete
| fail | release | cancel`, `GET /projects/{id}/tasks`. MCP: `create_task`,
`claim_next_task`, `release_task`, `list_tasks`; `complete_task`/`fail_task`
finish the claimed scheduler task when one exists (ad-hoc event-only
behavior otherwise). World state and the dashboard carry the task board with
blocked markers.

## Semantic memory (Milestone 9)

Shared, durable project knowledge: architecture decisions, API contracts,
conventions, known bugs, TODOs, tech debt, security concerns, notes. Context
stops living in one session's prompt window — any agent, in any future
session, can query what the team already knows.

- **Immutable entries, versioned by supersession**: a correction stores a
  new entry with `supersedes=<id>`; the old one is marked `superseded_by`
  and drops out of default queries (history stays reachable with
  `include_superseded`). Chains stay linear — superseding an already
  superseded entry is refused.
- **Search**: PostgreSQL full-text — a generated `tsvector` column (title +
  content) with a GIN index, `websearch_to_tsquery` matching,
  `ts_rank`-ordered results, plus `kind` and JSONB `tag` filters. Without a
  query, recency ordering. **pgvector path**: an embedding column slots in
  beside the tsvector later; the service and API contracts don't change.
- **Auto-context on join**: `register_agent` now includes the ten most
  recent active entries in its context bundle, so a fresh session starts
  knowing the decisions and conventions.
- Every store emits `knowledge.added` on the event bus (visible in the
  dashboard timeline).

Surfaces: REST (`POST /knowledge`, `GET /projects/{id}/knowledge?query=…`,
get/delete by id) and MCP (`store_memory`, `query_memory`).

## Milestone 1 decisions

| Decision | Rationale |
|---|---|
| Modular monolith, not microservices | One process is debuggable and fast to iterate; module boundaries preserve the option to split later |
| `create_app()` factory + `app.state` | Multiple app instances per test run; fakes injected without patching |
| Degraded startup instead of fail-fast | Coordinator is long-lived infrastructure; readiness reporting beats crash loops |
| Host port 8400 (API) / 5433 (Postgres) | Avoids collisions with common local services (8000, a local Postgres on 5432) |
| `uv` + lockfile, multi-stage Docker build | Reproducible installs; final image is slim, runs non-root |
| Async SQLAlchemy + asyncpg | Single event loop end-to-end; no thread pools for DB work |
| API versioned under `/api/v1` | Coordination protocol will evolve; agents pin a version |
