import { AgentsPanel } from "@/components/AgentsPanel";
import { LocksPanel } from "@/components/LocksPanel";
import { Scope } from "@/components/Scope";
import { TasksPanel } from "@/components/TasksPanel";
import { TheWire } from "@/components/TheWire";
import { Timeline } from "@/components/Timeline";
import { fetchWorldState } from "@/lib/api";
import type { WorldState } from "@/lib/types";
import { useLiveEvents, type WireStatus } from "@/lib/useLiveEvents";
import { cn, timeAgo } from "@/lib/utils";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";

const pad = (n: number) => String(n).padStart(2, "0");

/** The instrument cluster: four modules an operator reads in one sweep. */
function Overview({ state, wire }: { state: WorldState; wire: WireStatus }) {
  const alive = state.agents.filter((a) => a.alive).length;
  const counts = state.presence.counts;
  const open = state.tasks.filter(
    (t) => t.status === "todo" || t.status === "in_progress",
  );
  const blocked = open.filter((t) => t.blocked).length;
  const lastEvent = state.recent_events[0];

  const breakdown = (["busy", "waiting", "idle"] as const)
    .filter((s) => (counts[s] ?? 0) > 0)
    .map((s) => `${pad(counts[s])} ${s}`)
    .join(" · ");

  return (
    <div className="mb-4 grid gap-3 lg:grid-cols-[220px_1fr]">
      <Scope agents={state.agents} />
      <div className="grid grid-cols-2 gap-3">
        <div className="module">
          <p className="eyebrow">Agents live</p>
          <p
            key={alive}
            className={cn(
              "numeral num-pop",
              alive > 0 ? "glow-live text-live" : "text-muted",
            )}
          >
            {pad(alive)}
          </p>
          <p className="module-sub">
            of {pad(state.agents.length)} known{breakdown && ` — ${breakdown}`}
          </p>
        </div>
        <div className="module">
          <p className="eyebrow">Files held</p>
          <p
            key={state.locks.length}
            className={cn(
              "numeral num-pop",
              state.locks.length > 0 ? "text-contention" : "text-muted",
            )}
          >
            {pad(state.locks.length)}
          </p>
          <p className="module-sub">
            {state.lock_waiters.length > 0
              ? `${pad(state.lock_waiters.length)} queued behind`
              : "no contention"}
          </p>
        </div>
        <div className="module">
          <p className="eyebrow">Queue open</p>
          <p
            key={open.length}
            className={cn(
              "numeral num-pop",
              open.length > 0 ? "text-busy" : "text-muted",
            )}
          >
            {pad(open.length)}
          </p>
          <p className="module-sub">
            {blocked > 0 ? `${pad(blocked)} blocked on deps` : "nothing blocked"}
          </p>
        </div>
        <div className="module">
          <p className="eyebrow">Wire</p>
          <p
            className={cn(
              "numeral uppercase",
              wire === "live" ? "glow-live text-live" : "text-busy",
            )}
          >
            {wire === "live" ? "on" : "…"}
          </p>
          <p className="module-sub">
            {lastEvent
              ? `last traffic ${timeAgo(lastEvent.created_at)}`
              : "no traffic yet"}
          </p>
        </div>
      </div>
    </div>
  );
}

export function ProjectView({
  projectId,
  onBack,
}: {
  projectId: string;
  onBack: () => void;
}) {
  const wire = useLiveEvents(projectId);
  const { data: state, error } = useQuery({
    queryKey: ["world", projectId],
    queryFn: () => fetchWorldState(projectId),
    refetchInterval: 30_000, // safety net; the wire drives updates
  });

  return (
    <>
      <TheWire {...wire} />
      <div className="mx-auto max-w-6xl px-4 py-6">
        <div className="mb-4 flex flex-wrap items-baseline gap-x-4 gap-y-2">
          <button
            onClick={onBack}
            className="flex items-center gap-1 font-mono text-[10px] tracking-[0.22em] text-muted uppercase transition-colors hover:text-ink focus-visible:outline-2 focus-visible:outline-live"
          >
            <ArrowLeft className="size-3" aria-hidden /> all projects
          </button>
          <h1 className="font-display text-[34px] leading-none font-bold tracking-[0.06em] uppercase">
            {state?.project.name ?? projectId}
          </h1>
          <span className="font-mono text-[11px] text-muted">{projectId}</span>
        </div>

        {error && (
          <p className="py-8 text-sm text-contention">
            Could not load project state. ({String(error)})
          </p>
        )}

        {state && (
          <>
            <Overview state={state} wire={wire.status} />
            <div className="grid items-start gap-3 lg:grid-cols-12">
              <div className="flex flex-col gap-3 lg:col-span-7">
                <AgentsPanel agents={state.agents} />
                <TasksPanel tasks={state.tasks} agents={state.agents} />
              </div>
              <div className="flex flex-col gap-3 lg:col-span-5">
                <LocksPanel
                  locks={state.locks}
                  waiters={state.lock_waiters}
                  agents={state.agents}
                />
                <Timeline events={state.recent_events} agents={state.agents} />
              </div>
            </div>
          </>
        )}
      </div>
    </>
  );
}
