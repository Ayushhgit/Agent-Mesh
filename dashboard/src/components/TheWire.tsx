import type { MeshEvent } from "@/lib/types";
import type { WireStatus } from "@/lib/useLiveEvents";
import { describeEvent } from "@/lib/describeEvent";

/**
 * The wire: a thin live strip under the header. It pulses when an event
 * arrives and carries the last event inline — the board's one moving part.
 */
export function TheWire({
  status,
  lastEvent,
  pulse,
}: {
  status: WireStatus;
  lastEvent: MeshEvent | null;
  pulse: number;
}) {
  const live = status === "live";
  return (
    <div className="border-b border-line bg-surface">
      <div className="relative h-[3px] overflow-hidden">
        <div className="absolute inset-0 bg-line" />
        {live && (
          <div key={pulse} className="wire-pulse absolute inset-0 bg-live" />
        )}
      </div>
      <div className="mx-auto flex max-w-6xl items-center gap-3 px-4 py-1 font-mono text-[11px]">
        <span
          className={
            live
              ? "flex items-center gap-1.5 tracking-[0.2em] text-live uppercase"
              : "flex items-center gap-1.5 tracking-[0.2em] text-busy uppercase"
          }
        >
          <span
            className={
              live ? "size-1.5 rounded-full bg-live" : "size-1.5 rounded-full bg-busy"
            }
          />
          {live ? "wire live" : `wire ${status}`}
        </span>
        <span aria-hidden className="text-line">
          |
        </span>
        <span className="truncate text-muted">
          {lastEvent ? describeEvent(lastEvent) : "listening"}
        </span>
      </div>
    </div>
  );
}
