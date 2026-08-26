import { STATUS_TAB, StatusBadge } from "@/components/StatusBadge";
import { Badge } from "@/components/ui/badge";
import {
  Bay,
  BayBody,
  BayCode,
  BayCount,
  BayEmpty,
  BayHead,
  BayLabel,
  BayLead,
} from "@/components/ui/bay";
import type { Agent } from "@/lib/types";
import { cn, formatEta, timeAgo } from "@/lib/utils";

const pad = (n: number) => String(n).padStart(2, "0");

/** One agent = one strip on the board. The edge tab is its state. */
function AgentStrip({ agent }: { agent: Agent }) {
  const eta = formatEta(agent.eta_seconds);
  return (
    <div className={cn("strip", !agent.alive && "opacity-60")}>
      <span
        aria-hidden
        className={cn(
          "strip-tab",
          agent.alive ? STATUS_TAB[agent.status] : "bg-offline",
        )}
      />
      <div className="flex items-baseline gap-2.5">
        <span
          aria-hidden
          className={cn(
            "size-1.5 shrink-0 self-center rounded-full",
            agent.alive ? "dot-alive bg-live" : "bg-offline",
          )}
        />
        <span className="truncate font-display text-[19px] leading-none font-bold tracking-wide">
          {agent.name}
        </span>
        <span className="shrink-0 font-mono text-[9px] tracking-[0.16em] text-muted uppercase">
          {agent.tool}
        </span>
        <span className="ml-auto shrink-0">
          <StatusBadge status={agent.status} />
        </span>
      </div>
      <div className="mt-1.5 flex items-baseline gap-3 pl-4">
        <p
          className={cn(
            "min-w-0 flex-1 truncate font-mono text-xs",
            agent.current_task ? "text-ink/85" : "text-muted",
          )}
        >
          {agent.current_task ?? "— standing by"}
        </p>
        <span className="shrink-0 font-mono text-[10px] text-muted tabular-nums">
          seen {timeAgo(agent.last_seen_at)}
          {eta ? ` · eta ${eta}` : ""}
        </span>
      </div>
      {agent.capabilities.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1 pl-4">
          {agent.capabilities.slice(0, 4).map((cap) => (
            <Badge key={cap}>{cap}</Badge>
          ))}
        </div>
      )}
    </div>
  );
}

export function AgentsPanel({ agents }: { agents: Agent[] }) {
  const active = agents.filter((a) => a.alive);
  const gone = agents.filter((a) => !a.alive);
  return (
    <Bay>
      <BayHead>
        <BayCode>AG</BayCode>
        <BayLabel>Agents</BayLabel>
        <BayLead />
        <BayCount>
          {pad(active.length)} live / {pad(agents.length)} known
        </BayCount>
      </BayHead>
      <BayBody>
        {agents.length === 0 && <BayEmpty>no agents checked in</BayEmpty>}
        {[...active, ...gone].map((agent) => (
          <AgentStrip key={agent.id} agent={agent} />
        ))}
      </BayBody>
    </Bay>
  );
}
