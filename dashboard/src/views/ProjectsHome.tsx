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
import { fetchProjects } from "@/lib/api";
import { cn, timeAgo } from "@/lib/utils";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";

const pad = (n: number) => String(n).padStart(2, "0");

export function ProjectsHome({ onOpen }: { onOpen: (id: string) => void }) {
  const { data: projects, isLoading, error } = useQuery({
    queryKey: ["projects"],
    queryFn: fetchProjects,
    refetchInterval: 10_000,
  });

  if (isLoading)
    return (
      <p className="p-8 font-mono text-[10px] tracking-[0.26em] text-muted uppercase">
        loading board…
      </p>
    );
  if (error)
    return (
      <p className="p-8 text-sm text-contention">
        Coordinator unreachable at /api — is it running? ({String(error)})
      </p>
    );

  const totalLive = projects?.reduce((n, p) => n + p.agents_alive, 0) ?? 0;
  const totalHeld = projects?.reduce((n, p) => n + p.locks_active, 0) ?? 0;

  return (
    <div className="mx-auto max-w-6xl px-4 py-7">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-display text-[34px] leading-none font-bold tracking-[0.06em] uppercase">
            Projects
          </h1>
          <p className="mt-2 max-w-md text-sm text-muted">
            Every repository with an{" "}
            <span className="font-mono text-[12px]">.agent/</span> marker that has
            checked in with this coordinator.
          </p>
        </div>
        <div className="flex gap-3">
          <div className="module min-w-28">
            <p className="eyebrow">Agents live</p>
            <p
              className={cn(
                "numeral !text-[32px]",
                totalLive > 0 ? "glow-live text-live" : "text-muted",
              )}
            >
              {pad(totalLive)}
            </p>
          </div>
          <div className="module min-w-28">
            <p className="eyebrow">Files held</p>
            <p
              className={cn(
                "numeral !text-[32px]",
                totalHeld > 0 ? "text-contention" : "text-muted",
              )}
            >
              {pad(totalHeld)}
            </p>
          </div>
        </div>
      </div>

      <Bay>
        <BayHead>
          <BayCode>PR</BayCode>
          <BayLabel>Board</BayLabel>
          <BayLead />
          <BayCount>{pad(projects?.length ?? 0)} projects</BayCount>
        </BayHead>
        <BayBody>
          {projects && projects.length === 0 && (
            <BayEmpty>no projects — run agentmesh-init in a repository</BayEmpty>
          )}
          {projects?.map((project) => (
            <button
              key={project.id}
              onClick={() => onOpen(project.id)}
              className="strip group block w-full text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-live"
            >
              <span
                aria-hidden
                className={cn(
                  "strip-tab",
                  project.agents_alive > 0 ? "bg-live" : "bg-offline",
                )}
              />
              <span className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                <span className="font-display text-[21px] leading-none font-bold tracking-wide">
                  {project.name}
                </span>
                <span className="font-mono text-[11px] text-muted">{project.id}</span>
                <span className="ml-auto flex items-baseline gap-4 font-mono text-[11px] tabular-nums">
                  <span
                    className={project.agents_alive > 0 ? "text-live" : "text-muted"}
                  >
                    {pad(project.agents_alive)}/{pad(project.agents_total)} live
                  </span>
                  <span
                    className={
                      project.locks_active > 0 ? "text-contention" : "text-muted"
                    }
                  >
                    {pad(project.locks_active)} held
                  </span>
                  <span className="hidden text-muted sm:inline">
                    created {timeAgo(project.created_at)}
                  </span>
                  <ArrowRight
                    aria-hidden
                    className="size-3.5 self-center text-muted transition-transform group-hover:translate-x-0.5 group-hover:text-ink motion-reduce:transition-none"
                  />
                </span>
              </span>
            </button>
          ))}
        </BayBody>
      </Bay>
    </div>
  );
}
