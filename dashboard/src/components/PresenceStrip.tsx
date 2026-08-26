import type { AgentStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const ORDER: AgentStatus[] = ["online", "busy", "waiting", "idle", "offline"];

const TONE: Record<AgentStatus, string> = {
  online: "text-live",
  busy: "text-busy",
  waiting: "text-waiting",
  idle: "text-muted",
  offline: "text-offline",
};

const pad = (n: number) => String(n).padStart(2, "0");

/** Board totals: zero-padded counts, color only where the count is live. */
export function PresenceStrip({ counts }: { counts: Record<AgentStatus, number> }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 font-mono text-[11px] tracking-wider uppercase">
      {ORDER.map((status) => {
        const count = counts[status] ?? 0;
        return (
          <span key={status} className="flex items-baseline gap-1.5">
            <span
              className={cn(
                "text-sm font-bold tabular-nums",
                count > 0 ? TONE[status] : "text-line",
              )}
            >
              {pad(count)}
            </span>
            <span className="text-muted">{status}</span>
          </span>
        );
      })}
    </div>
  );
}
