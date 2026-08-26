# AgentMesh coordination rules

Drop this into your coding tool's rules file (`CLAUDE.md`, `.cursorrules`,
`GEMINI.md`, Kiro steering, …) so the agent uses the mesh without prompting —
or let `agentmesh-init --tool all --rules` write it into every tool's rules
file for you (canonical copy: `server/src/agentmesh/templates/agent_rules.md`).

---

This repository is coordinated by AgentMesh. Multiple AI sessions may be
working here at the same time. Follow these rules:

1. **Join first.** At the start of the session, call `register_agent` with a
   short descriptive name (e.g. "backend-dev") and your tool name. Read the
   returned context: who else is working, what files are locked, recent
   events, and the project knowledge (decisions, conventions, known bugs).

2. **Lock before you edit.** Call `lock_file` for every file before
   modifying it, and `unlock_file` as soon as you are done. If a lock is
   queued, either wait (`wait_for_lock`) or work on something else first. If
   you are told a wait would deadlock, release your locks and retry.

3. **Broadcast changes that affect others.** After changing an API, schema,
   or docs, call `publish_event` (`api.changed`, `schema.changed`,
   `docs.updated`) with a payload saying what changed. Report test results
   with `tests.passed` / `tests.failed`.

4. **Use the shared task queue.** Pull work with `claim_next_task` when
   idle. Break large work into tasks with `create_task`, using `depends_on`
   for ordering. Call `complete_task` / `fail_task` when finished. Announce
   ad-hoc work with `start_task`.

5. **Remember for the team.** Store durable facts with `store_memory`
   (decisions, API contracts, conventions, known bugs, tech debt, security
   concerns). Before making an architectural choice, `query_memory` — the
   decision may already exist.

6. **Check the world.** `get_world_state` and `get_recent_changes` tell you
   what happened while you were working. `broadcast` sends a message to all
   agents.

7. **Worker mode.** When asked to act as a worker, loop on `wait_for_work`:
   it blocks until a claimable task or a broadcast arrives (heartbeats stay
   automatic). On `task_available` call `claim_next_task` and do the work;
   on `message` act on it; on `timeout` just call `wait_for_work` again.
   Need something from another agent? Don't build it yourself —
   `create_task` describing exactly what you need (their worker loop picks
   it up), then continue other work or wait on the task.
