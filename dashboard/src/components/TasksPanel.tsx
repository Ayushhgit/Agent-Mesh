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
import type { Agent, Task, TaskStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const pad = (n: number) => String(n).padStart(2, "0");

const STATUS_VARIANT: Record<
  TaskStatus,
  "neutral" | "busy" | "live" | "contention" | "offline"
> = {
  todo: "neutral",
  in_progress: "busy",
  done: "live",
  failed: "contention",
  cancelled: "offline",
};

const STATUS_TAB: Record<TaskStatus, string> = {
  todo: "bg-offline",
  in_progress: "bg-busy",
  done: "bg-live",
  failed: "bg-contention",
  cancelled: "bg-offline",
};

function TaskStrip({
  task,
  agents,
  seq,
}: {
  task: Task;
  agents: Agent[];
  /** Position in the live queue (claim order); closed tasks carry none. */
  seq?: number;
}) {
  const assignee = agents.find((a) => a.id === task.assigned_to)?.name;
  const finished = task.status === "done" || task.status === "cancelled";
  return (
    <div className={cn("strip", finished && "opacity-55")}>
      <span
        aria-hidden
        className={cn(
          "strip-tab",
          task.blocked ? "tab-hazard-wait" : STATUS_TAB[task.status],
        )}
      />
      <div className="flex items-baseline gap-2.5">
        <span className="shrink-0 font-mono text-[10px] text-muted tabular-nums">
          {seq !== undefined ? pad(seq) : "--"}
        </span>
        <span
          className={cn(
            "min-w-0 flex-1 truncate text-[13px]",
            task.status === "done" && "text-muted line-through",
          )}
        >
          {task.title}
        </span>
        {task.blocked ? (
          <Badge variant="waiting">hold · {task.waiting_on.length} dep</Badge>
        ) : (
          <Badge variant={STATUS_VARIANT[task.status]}>
            {task.status.replace("_", " ")}
          </Badge>
        )}
        {task.priority !== 0 && <Badge>p{task.priority}</Badge>}
        <span className="hidden shrink-0 font-mono text-[10px] text-muted sm:inline">
          {assignee ?? ""}
        </span>
      </div>
    </div>
  );
}

export function TasksPanel({ tasks, agents }: { tasks: Task[]; agents: Agent[] }) {
  const open = tasks.filter((t) => t.status === "todo" || t.status === "in_progress");
  const closed = tasks.filter((t) => !open.includes(t));
  const blocked = open.filter((t) => t.blocked).length;
  return (
    <Bay>
      <BayHead>
        <BayCode>QU</BayCode>
        <BayLabel>Queue</BayLabel>
        <BayLead />
        <BayCount>
          {pad(open.length)} open{blocked > 0 && ` / ${pad(blocked)} held`}
        </BayCount>
      </BayHead>
      <BayBody className="scroll-quiet max-h-[22rem] overflow-y-auto">
        {tasks.length === 0 && <BayEmpty>queue empty</BayEmpty>}
        {open.map((task, i) => (
          <TaskStrip key={task.id} task={task} agents={agents} seq={i + 1} />
        ))}
        {closed.map((task) => (
          <TaskStrip key={task.id} task={task} agents={agents} />
        ))}
      </BayBody>
    </Bay>
  );
}
