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
import type { Agent, Lock, LockWaiter } from "@/lib/types";
import { cn, timeAgo } from "@/lib/utils";

const pad = (n: number) => String(n).padStart(2, "0");

function agentName(agents: Agent[], id: string): string {
  return agents.find((a) => a.id === id)?.name ?? id.slice(0, 8);
}

export function LocksPanel({
  locks,
  waiters,
  agents,
}: {
  locks: Lock[];
  waiters: LockWaiter[];
  agents: Agent[];
}) {
  return (
    <Bay>
      <BayHead>
        <BayCode>HD</BayCode>
        <BayLabel>Holds</BayLabel>
        <BayLead />
        <BayCount>
          {pad(locks.length)} held
          {waiters.length > 0 && ` / ${pad(waiters.length)} queued`}
        </BayCount>
      </BayHead>
      <BayBody>
        {locks.length === 0 && waiters.length === 0 && (
          <BayEmpty>no files held</BayEmpty>
        )}
        {locks.map((lock) => (
          <div key={lock.id} className="strip">
            <span
              aria-hidden
              className={cn(
                "strip-tab",
                lock.mode === "exclusive" ? "tab-hazard" : "bg-offline",
              )}
            />
            <div className="flex items-baseline gap-2">
              <span className="min-w-0 flex-1 truncate font-mono text-xs font-medium">
                {lock.path}
              </span>
              <Badge variant={lock.mode === "exclusive" ? "contention" : "neutral"}>
                {lock.mode === "exclusive" ? "excl" : "shared"}
              </Badge>
            </div>
            <p className="mt-1 font-mono text-[10px] text-muted">
              {agentName(agents, lock.agent_id)} · {timeAgo(lock.acquired_at)}
            </p>
          </div>
        ))}
        {waiters.map((waiter) => (
          <div key={waiter.id} className="strip opacity-75">
            <span aria-hidden className="strip-tab bg-waiting" />
            <div className="flex items-baseline gap-2">
              <span className="min-w-0 flex-1 truncate font-mono text-xs">
                {waiter.path}
              </span>
              <Badge variant="waiting">queued</Badge>
            </div>
            <p className="mt-1 font-mono text-[10px] text-muted">
              {agentName(agents, waiter.agent_id)} waiting · {waiter.mode}
            </p>
          </div>
        ))}
      </BayBody>
    </Bay>
  );
}
