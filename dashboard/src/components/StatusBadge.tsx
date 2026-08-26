import { Badge } from "@/components/ui/badge";
import type { AgentStatus } from "@/lib/types";

const VARIANT: Record<AgentStatus, "live" | "busy" | "waiting" | "neutral" | "offline"> = {
  online: "live",
  busy: "busy",
  waiting: "waiting",
  idle: "neutral",
  offline: "offline",
};

export function StatusBadge({ status }: { status: AgentStatus }) {
  return <Badge variant={VARIANT[status]}>{status}</Badge>;
}

export const STATUS_TAB: Record<AgentStatus, string> = {
  online: "bg-live",
  busy: "bg-busy",
  waiting: "bg-waiting",
  idle: "bg-offline",
  offline: "bg-offline",
};
