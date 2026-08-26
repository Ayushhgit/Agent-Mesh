import { ProjectsHome } from "@/views/ProjectsHome";
import { ProjectView } from "@/views/ProjectView";
import { Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";

function useTheme() {
  const [dark, setDark] = useState(
    () => localStorage.getItem("agentmesh-theme") !== "light",
  );
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("agentmesh-theme", dark ? "dark" : "light");
  }, [dark]);
  return { dark, toggle: () => setDark((d) => !d) };
}

/** Operator's clock: UTC, to the second. */
function UtcClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    <time
      className="font-mono text-xs font-medium text-ink tabular-nums"
      dateTime={now.toISOString()}
    >
      {pad(now.getUTCHours())}:{pad(now.getUTCMinutes())}:{pad(now.getUTCSeconds())}
      <span className="ml-1.5 text-[9px] tracking-[0.2em] text-muted">UTC</span>
    </time>
  );
}

export default function App() {
  const { dark, toggle } = useTheme();
  const [projectId, setProjectId] = useState<string | null>(
    () => new URLSearchParams(location.search).get("project"),
  );

  const open = (id: string | null) => {
    setProjectId(id);
    const url = id ? `?project=${encodeURIComponent(id)}` : location.pathname;
    history.pushState(null, "", url);
  };

  useEffect(() => {
    const onPop = () =>
      setProjectId(new URLSearchParams(location.search).get("project"));
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  return (
    <div className="min-h-screen">
      <div aria-hidden className="scanlines" />
      <header className="border-b-2 border-ink bg-surface">
        <div className="mx-auto flex max-w-6xl items-center gap-x-4 px-4 py-2.5">
          <span
            aria-hidden
            className="grid size-6 shrink-0 place-items-center border border-ink"
          >
            <span className="dot-alive size-1.5 rounded-full bg-live" />
          </span>
          <span className="font-display text-[22px] leading-none font-bold tracking-[0.28em] uppercase">
            Agentmesh
          </span>
          <span className="hidden self-center border-l border-line pl-4 font-mono text-[9px] leading-3 tracking-[0.22em] text-muted uppercase sm:inline">
            multi-agent
            <br />
            ops board
          </span>
          <span className="ml-auto flex items-center gap-4">
            <UtcClock />
            <button
              onClick={toggle}
              aria-label={dark ? "Switch to day board" : "Switch to night board"}
              className="border border-line bg-strip p-1.5 text-muted transition-colors hover:border-ink hover:text-ink focus-visible:outline-2 focus-visible:outline-live"
            >
              {dark ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
            </button>
          </span>
        </div>
      </header>
      {projectId ? (
        <ProjectView projectId={projectId} onBack={() => open(null)} />
      ) : (
        <ProjectsHome onOpen={open} />
      )}
    </div>
  );
}
