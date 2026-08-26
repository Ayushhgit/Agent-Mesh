import type { MeshEvent } from "./types";

/** One human-readable line per event, used by the wire and the timeline. */
export function describeEvent(event: MeshEvent): string {
  const p = event.payload;
  switch (event.type) {
    case "agent.joined":
      return `${p.name ?? "agent"} joined (${p.tool ?? "unknown tool"})`;
    case "agent.disconnected":
      return p.reason === "expired" ? "agent timed out" : "agent disconnected";
    case "agent.revived":
      return "agent reconnected";
    case "file.locked":
      return `locked ${p.path} (${p.mode})`;
    case "file.unlocked":
      return `unlocked ${p.path} (${p.reason})`;
    case "file.lock_queued":
      return `waiting for ${p.path} (#${p.position} in queue)`;
    case "api.changed":
      return `API changed${p.endpoint ? `: ${p.endpoint}` : ""}`;
    case "schema.changed":
      return "database schema changed";
    case "docs.updated":
      return "documentation updated";
    case "tests.passed":
      return "tests passed";
    case "tests.failed":
      return "tests failed";
    case "security.issue":
      return "security issue reported";
    case "task.created":
      return `task queued${p.title ? `: ${p.title}` : ""}`;
    case "task.ready":
      return `task unblocked${p.title ? `: ${p.title}` : ""}`;
    case "task.released":
      return `task returned to queue${p.title ? `: ${p.title}` : ""}`;
    case "task.cancelled":
      return `task cancelled${p.title ? `: ${p.title}` : ""}`;
    case "task.started":
      return `task started${p.title ? `: ${p.title}` : ""}`;
    case "task.finished":
      return `task finished${p.title ? `: ${p.title}` : ""}`;
    case "task.failed":
      return `task failed${p.title ? `: ${p.title}` : ""}`;
    case "message.broadcast":
      return typeof p.message === "string" ? p.message : "broadcast message";
    case "knowledge.added":
      return `knowledge saved${p.title ? `: ${p.title}` : ""} (${p.kind ?? "note"})`;
    default:
      return event.type;
  }
}

/** Timeline accent per event family. */
export function eventTone(
  type: string,
): "live" | "busy" | "waiting" | "contention" | "neutral" {
  if (type.startsWith("agent.")) return "live";
  if (type === "file.locked" || type === "file.lock_queued") return "contention";
  if (type === "file.unlocked") return "neutral";
  if (type === "tests.failed" || type === "task.failed" || type === "security.issue")
    return "contention";
  if (type === "tests.passed" || type === "task.finished") return "live";
  return "waiting";
}
