/** Mirrors the coordinator's /api/v1 response shapes. */

export type AgentStatus = "online" | "idle" | "busy" | "waiting" | "offline";
export type LockMode = "exclusive" | "shared";

export interface ProjectSummary {
  id: string;
  name: string;
  created_at: string;
  agents_total: number;
  agents_alive: number;
  locks_active: number;
}

export interface Agent {
  id: string;
  project_id: string;
  name: string;
  tool: string;
  capabilities: string[];
  status: AgentStatus;
  alive: boolean;
  current_task: string | null;
  eta_seconds: number | null;
  registered_at: string;
  last_seen_at: string;
}

export interface Lock {
  id: string;
  project_id: string;
  path: string;
  agent_id: string;
  mode: LockMode;
  acquired_at: string;
  expires_at: string;
}

export interface LockWaiter {
  id: string;
  path: string;
  agent_id: string;
  mode: LockMode;
  enqueued_at: string;
}

export type TaskStatus = "todo" | "in_progress" | "done" | "failed" | "cancelled";

export interface Task {
  id: string;
  project_id: string;
  title: string;
  description: string;
  status: TaskStatus;
  blocked: boolean;
  priority: number;
  depends_on: string[];
  waiting_on: string[];
  created_by: string | null;
  assigned_to: string | null;
  summary: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface MeshEvent {
  id: string;
  type: string;
  project_id: string;
  agent_id: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface WorldState {
  project: { id: string; name: string; created_at: string };
  generated_at: string;
  agents: Agent[];
  presence: { counts: Record<AgentStatus, number>; total: number };
  locks: Lock[];
  lock_waiters: LockWaiter[];
  tasks: Task[];
  recent_events: MeshEvent[];
}
