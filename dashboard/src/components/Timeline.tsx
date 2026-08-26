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
import { describeEvent, eventTone } from "@/lib/describeEvent";
import type { Agent, MeshEvent } from "@/lib/types";
import { cn } from "@/lib/utils";

const TONE_DOT: Record<ReturnType<typeof eventTone>, string> = {
  live: "bg-live",
  busy: "bg-busy",
  waiting: "bg-waiting",
  contention: "bg-contention",
  neutral: "bg-offline",
};

/** Wall-clock stamp, to the second — this bay reads as a log. */
function stamp(iso: string): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function Timeline({
  events,
  agents,
}: {
  events: MeshEvent[];
  agents: Agent[];
}) {
  return (
    <Bay>
      <BayHead>
        <BayCode>WL</BayCode>
        <BayLabel>Wire log</BayLabel>
        <BayLead />
        <BayCount>last {String(events.length).padStart(2, "0")}</BayCount>
      </BayHead>
      <BayBody className="scroll-quiet max-h-[26rem] overflow-y-auto">
        {events.length === 0 && <BayEmpty>no traffic</BayEmpty>}
        {events.map((event) => {
          const actor = agents.find((a) => a.id === event.agent_id)?.name;
          return (
            <div
              key={event.id}
              className="flex items-baseline gap-2.5 border-b border-line-soft px-3.5 py-1.5 font-mono text-[11px] transition-colors last:border-b-0 hover:bg-strip"
            >
              <span className="shrink-0 text-muted tabular-nums">
                {stamp(event.created_at)}
              </span>
              <span
                aria-hidden
                className={cn(
                  "size-1.5 shrink-0 self-center rounded-full",
                  TONE_DOT[eventTone(event.type)],
                )}
              />
              <span className="min-w-0 flex-1 truncate text-ink/85">
                {describeEvent(event)}
              </span>
              {actor && <span className="shrink-0 text-muted">{actor}</span>}
            </div>
          );
        })}
      </BayBody>
    </Bay>
  );
}
