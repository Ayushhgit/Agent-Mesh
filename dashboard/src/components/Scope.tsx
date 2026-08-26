import type { Agent, AgentStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

/* Deterministic bearing per agent so blips do not jump between refreshes. */
function bearing(id: string): number {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  return h % 360;
}

/* Ring by state: working agents track close to the centre. */
const RADIUS: Record<AgentStatus, number> = {
  busy: 22,
  online: 36,
  waiting: 44,
  idle: 44,
  offline: 47,
};

const BLIP: Record<AgentStatus, string> = {
  online: "bg-live",
  busy: "bg-busy",
  waiting: "bg-waiting",
  idle: "bg-offline",
  offline: "bg-offline",
};

/**
 * The scope: a rotating radar sweep with one blip per agent. Bearing is a
 * hash of the agent id (stable), distance from centre encodes status.
 */
export function Scope({ agents }: { agents: Agent[] }) {
  const tracked = agents.filter((a) => a.alive);
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    <div className="module flex flex-col">
      <p className="eyebrow">Scope</p>
      <div className="scope mx-auto mt-2 w-full max-w-44">
        {/* range rings + axes */}
        <span className="scope-ring inset-[16%]" />
        <span className="scope-ring inset-[38%]" />
        <span className="scope-axis top-1/2 right-0 left-0 h-px" />
        <span className="scope-axis top-0 bottom-0 left-1/2 w-px" />
        <span className="scope-sweep" />
        {tracked.map((agent) => {
          const a = (bearing(agent.id) * Math.PI) / 180;
          const r = RADIUS[agent.status];
          const x = 50 + r * Math.cos(a);
          const y = 50 + r * Math.sin(a);
          return (
            <span
              key={agent.id}
              title={`${agent.name} — ${agent.status}`}
              className={cn("scope-blip dot-alive", BLIP[agent.status])}
              style={{ left: `${x}%`, top: `${y}%` }}
            />
          );
        })}
        {tracked.length === 0 && (
          <span className="absolute inset-0 grid place-items-center font-mono text-[9px] tracking-[0.3em] text-muted uppercase">
            clear
          </span>
        )}
      </div>
      <p className="module-sub mt-2 text-center">
        {pad(tracked.length)} tracked
      </p>
    </div>
  );
}
